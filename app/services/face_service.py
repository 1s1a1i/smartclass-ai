"""Face registration, camera frame processing and faculty verification.

Rules enforced here (not in the UI):
  * Enrollment needs recorded consent and at least `ai_min_enroll_images` clear photos, each with
    exactly one face. Photos that disagree with each other are rejected.
  * A frame can only change a record that is still unmarked or was set by AI. A faculty decision
    is never overwritten by recognition.
  * An AI match is applied at most once per student per session (repeat detections are counted,
    not re-applied).
  * Absence is never inferred from a missed detection. Unmarked stays unmarked until faculty decide.
  * Uncertain matches must be resolved by faculty before the attendance can be submitted.
"""
import hashlib
import hmac
import os
import secrets
import uuid
from collections import Counter
from datetime import datetime, timedelta

import numpy as np

from ..extensions import db
from ..models import (AttendanceRecord, AttendanceSession, FaceEmbedding, FaceProfile,
                      ManualVerification, RecognitionResult, RecognitionSession, Student, User)
from ..timeutil import utcnow
from . import face_engine as engine
from .attendance_service import AttendanceError, submit as submit_attendance, suggest_status
from .notification_service import notify
from .settings_service import get_float, get_int, get_setting


class FaceError(Exception):
    """Rule violation whose message is safe to show to the user."""


# ---------------------------------------------------------------- thresholds

def thresholds():
    return {
        "auto": get_float("ai_auto_distance"),
        "verify": get_float("ai_verify_distance"),
        "margin": get_float("ai_margin"),
        "min_px": get_int("ai_min_face_px"),
        "blur": get_float("ai_blur_threshold"),
        "bright": get_float("ai_min_brightness"),
    }


# ---------------------------------------------------------------- pure matching rule

def classify_match(best_by_student: dict, auto_t: float, verify_t: float, margin: float):
    """Decide what one detected face means.

    best_by_student: {student_id: smallest distance from this face to that student's photos}
    Returns (category, student_id, candidate_ids, distance):
      unknown   nobody is close enough (distance > verify threshold)
      multiple  two or more different students are both close and nearly equally close
      auto      clear match at or below the auto threshold -> added to the draft
      suggest   plausible match between the two thresholds -> faculty must verify
    """
    if not best_by_student:
        return "unknown", None, [], None
    ranked = sorted(best_by_student.items(), key=lambda kv: kv[1])
    sid1, d1 = ranked[0]
    if d1 > verify_t:
        return "unknown", None, [], d1
    close = [sid for sid, d in ranked if d <= verify_t and (d - d1) < margin]
    if len(close) > 1:
        return "multiple", None, close, d1
    if d1 <= auto_t:
        return "auto", sid1, [sid1], d1
    return "suggest", sid1, [sid1], d1


REFERENCE_DISTANCE = 0.6  # dlib's usual 'same person' reference distance


def score_from_distance(distance: float) -> float:
    """Heuristic 0-100 'match score' for display. It is NOT a calibrated probability."""
    if distance is None:
        return 0.0
    return round(max(0.0, min(1.0, 1.0 - distance / REFERENCE_DISTANCE)) * 100, 1)


# ---------------------------------------------------------------- registration status

def profile_status(profile, now=None) -> str:
    """'registered' | 'pending' | 'reenroll' (the label shown to admins)."""
    if profile is None or not profile.embeddings:
        return "pending"
    now = now or utcnow()
    if profile.stored_status == "reenroll":
        return "reenroll"
    if profile.model_name != engine.MODEL_NAME:
        return "reenroll"
    if profile.enrolled_at and (now - profile.enrolled_at) > timedelta(days=get_int("ai_reenroll_days")):
        return "reenroll"
    return "registered"


STATUS_LABELS = {"registered": "Registered", "pending": "Pending", "reenroll": "Re-enrollment Required"}


def enrolled_vectors(section_id: int, now=None) -> dict:
    """{student_id: (n, 128) array} for active students of the section with a valid registration."""
    rows = (db.session.query(FaceProfile, FaceEmbedding.vector)
            .join(FaceEmbedding, FaceEmbedding.profile_id == FaceProfile.id)
            .join(Student, FaceProfile.student_id == Student.id)
            .filter(Student.section_id == section_id, Student.enrollment_active.is_(True)).all())
    grouped = {}
    seen_profiles = {}
    for profile, blob in rows:
        if profile.id not in seen_profiles:
            seen_profiles[profile.id] = profile_status(profile, now) == "registered"
        if seen_profiles[profile.id]:
            grouped.setdefault(profile.student_id, []).append(np.frombuffer(blob, dtype=np.float32).astype(np.float64))
    return {sid: np.vstack(vecs) for sid, vecs in grouped.items()}


# ---------------------------------------------------------------- enrollment

def _photo_dir(student_id):
    from flask import current_app
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], "faces", str(student_id))
    os.makedirs(folder, exist_ok=True)
    return folder


def _check_one_photo(data: bytes):
    """Return (problem, rgb, observation). problem is None when the photo is acceptable."""
    from flask import current_app
    try:
        rgb = engine.decode_image(data)
    except ValueError as exc:
        return str(exc), None, None
    min_px = max(get_int("ai_min_face_px"), 100)  # enrollment photos must be closer than live frames
    if engine.brightness(rgb) < get_float("ai_min_brightness"):
        return "The photo is too dark.", None, None
    observations = engine.detect(rgb)
    if not observations:
        return "No face found. Use a front-facing, well-lit photo.", None, None
    if len(observations) > 1:
        return "More than one face is visible. Only the student may be in the photo.", None, None
    ob = observations[0]
    h, w = rgb.shape[:2]
    if ob.top <= 0 or ob.left <= 0 or ob.bottom >= h or ob.right >= w:
        return "The face is cut off at the edge of the photo.", None, None
    if ob.width < min_px:
        return "The face is too small in the photo. Move closer.", None, None
    if ob.blur < get_float("ai_blur_threshold"):
        return "The photo is blurry. Hold still and try again.", None, None
    return None, rgb, ob


def enroll(student: Student, files, actor: User, consent: bool) -> dict:
    """Register or replace a student's face profile from photos.

    files: list of (filename, bytes). Returns a report with accepted count and per-file problems.
    Existing embeddings are replaced only when enough acceptable photos are provided, so a bad
    upload never removes a working registration.
    """
    if not consent:
        raise FaceError("Record the student's consent before face enrollment.")
    ready, message = engine.status()
    if not ready:
        raise FaceError(message)
    if not files:
        raise FaceError("Upload at least one photo or capture from the webcam.")

    accepted, problems = [], []
    for name, data in files:
        problem, rgb, ob = _check_one_photo(data)
        if problem:
            problems.append({"file": name, "problem": problem})
            continue
        accepted.append((name, rgb, ob))

    needed = get_int("ai_min_enroll_images")
    report = {"accepted": len(accepted), "needed": needed, "problems": problems, "status": None}
    if len(accepted) < needed:
        report["status"] = "pending"
        report["reason"] = f"{len(accepted)} of {needed} required clear photos were accepted."
        _ensure_profile(student, actor, consent_at=utcnow())
        db.session.commit()
        return report

    vectors = np.vstack([ob.encoding for _, _, ob in accepted])
    centroid = vectors.mean(axis=0)
    spread = np.linalg.norm(vectors - centroid, axis=1)
    if spread.max() > get_float("ai_verify_distance"):
        report["status"] = "pending"
        report["reason"] = "The photos do not look like the same person. Upload clear photos of this student only."
        db.session.commit()
        return report

    profile = _ensure_profile(student, actor, consent_at=utcnow())
    for emb in list(profile.embeddings):
        _delete_file(emb.image_filename)
        db.session.delete(emb)
    db.session.flush()

    from flask import current_app
    import cv2  # noqa: WPS433 (available whenever the face engine is available)
    folder = _photo_dir(student.id)
    for name, rgb, ob in accepted:
        stored = f"{uuid.uuid4().hex}.jpg"
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        cv2.imwrite(os.path.join(folder, stored), bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        db.session.add(FaceEmbedding(
            profile_id=profile.id, vector=ob.encoding.astype(np.float32).tobytes(),
            quality_score=round(float(ob.blur), 2),
            image_filename=os.path.relpath(os.path.join(folder, stored), current_app.config["UPLOAD_FOLDER"])))
    profile.stored_status = "registered"
    profile.enrolled_at = utcnow()
    profile.reenroll_reason = None
    profile.model_name = engine.MODEL_NAME
    _audit(actor, "face.enroll", f"student={student.id} images={len(accepted)}")
    db.session.commit()
    report["status"] = "registered"
    report["reason"] = f"Registered from {len(accepted)} photos."
    return report


def _ensure_profile(student, actor, consent_at):
    profile = student.face_profile
    if profile is None:
        profile = FaceProfile(student_id=student.id, stored_status="pending", consent_at=consent_at,
                              consent_recorded_by_id=actor.id)
        db.session.add(profile)
        db.session.flush()
    else:
        profile.consent_at = consent_at
        profile.consent_recorded_by_id = actor.id
    return profile


def flag_reenroll(student: Student, reason: str, actor: User):
    profile = student.face_profile
    if profile is None or not profile.embeddings:
        raise FaceError("This student has no registered face profile to flag.")
    profile.stored_status = "reenroll"
    profile.reenroll_reason = (reason or "Flagged by administrator")[:255]
    _audit(actor, "face.flag_reenroll", f"student={student.id}")
    db.session.commit()


def delete_profile(student: Student, actor: User):
    profile = student.face_profile
    if profile is None:
        raise FaceError("This student has no face profile.")
    for emb in profile.embeddings:
        _delete_file(emb.image_filename)
    db.session.delete(profile)
    _audit(actor, "face.delete", f"student={student.id}")
    db.session.commit()


def reference_photo_path(student: Student):
    from flask import current_app
    profile = student.face_profile
    if profile is None or not profile.embeddings:
        return None
    return os.path.join(current_app.config["UPLOAD_FOLDER"], profile.embeddings[0].image_filename)


def _delete_file(relpath):
    from flask import current_app
    try:
        os.remove(os.path.join(current_app.config["UPLOAD_FOLDER"], relpath))
    except OSError:
        pass


def _audit(actor, action, detail):
    from ..models import AuditLog
    db.session.add(AuditLog(actor_id=actor.id if actor else None, action=action, detail=detail[:500]))


# ---------------------------------------------------------------- recognition sessions

def get_or_create_recognition(att_session: AttendanceSession, faculty_id: int) -> RecognitionSession:
    rs = RecognitionSession.query.filter_by(attendance_session_id=att_session.id).first()
    if rs is None:
        rs = RecognitionSession(attendance_session_id=att_session.id, faculty_id=faculty_id, status="active")
        db.session.add(rs)
        db.session.commit()
    return rs


def start(rs: RecognitionSession):
    if rs.attendance_session.status != "draft":
        raise FaceError("Attendance for this class is already submitted.")
    rs.status = "active"
    rs.stopped_at = None
    db.session.commit()


def stop(rs: RecognitionSession):
    if rs.status == "active":
        rs.status = "stopped"
        rs.stopped_at = utcnow()
        db.session.commit()


def new_bridge_token(rs: RecognitionSession) -> str:
    token = secrets.token_urlsafe(32)
    rs.bridge_token_hash = hashlib.sha256(token.encode()).hexdigest()
    db.session.commit()
    return token


def check_bridge_token(rs: RecognitionSession, token: str) -> bool:
    if not rs.bridge_token_hash or not token:
        return False
    return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), rs.bridge_token_hash)


def process_frame(rs: RecognitionSession, data: bytes, now: datetime | None = None) -> dict:
    """Run detection and matching on one camera frame and apply the rules. Returns a response dict."""
    now = now or datetime.now()
    if rs.status != "active":
        raise FaceError("Camera recognition is stopped for this class. Press Start Camera to resume.")
    att_session = rs.attendance_session
    if att_session.status != "draft":
        raise FaceError("Attendance for this class is already submitted.")
    try:
        rgb = engine.decode_image(data)
    except ValueError:
        raise FaceError("The camera frame could not be read.")

    t = thresholds()
    rs.frames_processed += 1
    rs.last_frame_at = utcnow()
    frame_no = rs.frames_processed
    flags = Counter()
    faces_out, messages = [], []
    brightness = engine.brightness(rgb)

    if brightness < t["bright"]:
        flags["lowlight"] += 1
        rs.last_face_count = rs.last_unknown_count = 0
        rs.last_flags = _flags_text(flags)
        db.session.commit()
        return {"ok": True, "frame_no": frame_no, "brightness": round(brightness), "faces": [],
                "messages": ["Low light. Improve the lighting or move the camera."], "flags": dict(flags)}

    observations = engine.detect(rgb)
    enrolled = enrolled_vectors(att_session.period.section_id, now=utcnow())
    records = {r.student_id: r for r in att_session.records}
    unknown = 0

    for ob in observations:
        face = {"box": ob.box, "width": ob.width}
        if ob.width < t["min_px"]:
            flags["small"] += 1
            face.update(category="retry", label="Too far or partly visible")
            faces_out.append(face)
            continue
        if ob.blur < t["blur"]:
            flags["blurry"] += 1
            face.update(category="retry", label="Blurry, hold still")
            faces_out.append(face)
            continue
        best = {sid: float(np.min(engine.distances(mat, ob.encoding))) for sid, mat in enrolled.items()}
        category, sid, candidates, dist = classify_match(best, t["auto"], t["verify"], t["margin"])
        face.update(category=category, distance=None if dist is None else round(dist, 3),
                    score=score_from_distance(dist))
        if category == "unknown":
            unknown += 1
            face["label"] = "Unknown student"
        elif category == "auto":
            outcome = _apply_auto(rs, records.get(sid), sid, dist, ob.box, frame_no, now)
            face.update(student=_student_brief(sid), label="Recognized" if outcome == "applied"
                        else "Already recognized")
            face["student_id"] = sid
            if outcome != "applied":
                flags["repeat"] += 1
        elif category == "suggest":
            _record_suggestion(rs, records.get(sid), sid, dist, ob.box, frame_no)
            face.update(student=_student_brief(sid), label="Needs verification", student_id=sid)
        else:  # multiple
            _record_multiple(rs, candidates, dist, ob.box, frame_no)
            face.update(label="Several possible students: choose on review screen")
        faces_out.append(face)

    if unknown:
        flags["unknown"] = unknown
    rs.last_face_count = len(observations)
    rs.last_unknown_count = unknown
    rs.last_flags = _flags_text(flags)
    db.session.commit()

    if not observations:
        messages.append("Face not clearly detected. Please retry or verify attendance manually.")
    if flags["blurry"]:
        messages.append("Some faces are blurry. Ask students to hold still.")
    if flags["small"]:
        messages.append("Some faces are too far or partly visible. Request another scan or verify manually.")
    if unknown:
        messages.append(f"{unknown} unknown face(s) in frame. They are not added to attendance.")
    return {"ok": True, "frame_no": frame_no, "brightness": round(brightness), "faces": faces_out,
            "messages": messages, "flags": dict(flags)}


def _flags_text(flags):
    return ",".join(f"{k}:{v}" for k, v in sorted(flags.items()))[:255]


def _student_brief(sid):
    s = db.session.get(Student, sid)
    return {"id": s.id, "name": s.name, "roll": s.roll_number} if s else None


def _apply_auto(rs, record, sid, dist, box, frame_no, now):
    """Apply a reliable match once. Returns 'applied' or 'repeat' or 'kept' (faculty decision stands)."""
    if record is None:
        return "kept"
    if record.marked_by != "manual" or record.status != "unmarked":
        # Already marked by AI, or a faculty decision exists: never override it.
        rs.duplicates_ignored += 1
        return "repeat" if record.marked_by == "ai" else "kept"
    record.status = "present"
    record.marked_by = "ai"
    record.confidence = score_from_distance(dist)
    if record.arrival_time is None:
        record.arrival_time = now.time().replace(microsecond=0)
    _resolve_student_results(rs, sid, None)
    db.session.add(RecognitionResult(
        recognition_session_id=rs.id, category="auto", student_id=sid, distance=round(dist, 4),
        score=record.confidence, bbox=str(box), frame_no=frame_no, resolved=True))
    return "applied"


def _record_suggestion(rs, record, sid, dist, box, frame_no):
    if record is None or record.status != "unmarked" or record.marked_by != "manual":
        return
    existing = RecognitionResult.query.filter_by(recognition_session_id=rs.id, category="suggest",
                                                 student_id=sid, resolved=False).first()
    if existing:
        existing.distance = min(existing.distance or dist, dist)
        existing.frame_no = frame_no
        existing.bbox = str(box)
        return
    db.session.add(RecognitionResult(
        recognition_session_id=rs.id, category="suggest", student_id=sid, distance=round(dist, 4),
        score=score_from_distance(dist), bbox=str(box), frame_no=frame_no))


def _record_multiple(rs, candidates, dist, box, frame_no):
    key = ",".join(str(c) for c in sorted(candidates))
    existing = [r for r in RecognitionResult.query.filter_by(recognition_session_id=rs.id,
                                                            category="multiple", resolved=False).all()
                if r.candidate_ids == key]
    if existing:
        existing[0].frame_no = frame_no
        return
    db.session.add(RecognitionResult(
        recognition_session_id=rs.id, category="multiple", candidate_ids=key, distance=round(dist, 4),
        bbox=str(box), frame_no=frame_no))


def _resolve_student_results(rs, sid, _unused=None):
    for r in RecognitionResult.query.filter_by(recognition_session_id=rs.id, resolved=False).all():
        if r.category == "suggest" and r.student_id == sid:
            r.resolved = True
        elif r.category == "multiple" and sid is not None and str(sid) in (r.candidate_ids or "").split(","):
            r.resolved = True


def unresolved_results(rs):
    return (RecognitionResult.query.filter_by(recognition_session_id=rs.id, resolved=False)
            .filter(RecognitionResult.category.in_(["suggest", "multiple"]))
            .order_by(RecognitionResult.created_at).all())


# ---------------------------------------------------------------- faculty decisions

def verify(rs: RecognitionSession, record: AttendanceRecord, action: str, actor: User,
           remarks: str | None = None):
    """Faculty decision on one student. Every decision is written to ManualVerification."""
    if action not in ("present", "absent", "late", "od", "remark", "confirm_ai"):
        raise FaceError("Choose a valid action.")
    att_session = rs.attendance_session
    if att_session.status != "draft":
        raise FaceError("Attendance for this class is already submitted; use a correction instead.")
    if record.session_id != att_session.id:
        raise FaceError("That student does not belong to this class.")
    previous = record.status
    if action == "remark":
        new_status = record.status
    elif action == "confirm_ai":
        # Confirming a recognition means 'present' (or keep 'late' if already set). Any earlier
        # decision is replaced, and the ManualVerification row keeps the previous status.
        new_status = "late" if record.status == "late" else "present"
        record.marked_by = "ai_verified"
        if record.arrival_time is None:
            record.arrival_time = datetime.now().time().replace(microsecond=0)
    else:
        new_status = action
        record.marked_by = "manual_verification"
    record.status = new_status
    if remarks is not None:
        record.remarks = remarks.strip()[:255] or None
    _resolve_student_results(rs, record.student_id, None)
    db.session.add(ManualVerification(
        attendance_record_id=record.id, recognition_session_id=rs.id, action=action,
        previous_status=previous, new_status=new_status, remarks=(remarks or "").strip()[:255] or None,
        verified_by_id=actor.id))
    db.session.commit()


def resolve_multiple(rs: RecognitionSession, result: RecognitionResult, chosen_student_id, actor: User):
    if result.resolved or result.category != "multiple":
        raise FaceError("This item has already been resolved.")
    if chosen_student_id is None:
        result.resolved = True  # faculty: none of the candidates is in this frame
        db.session.commit()
        return
    if str(chosen_student_id) not in (result.candidate_ids or "").split(","):
        raise FaceError("Choose one of the listed students.")
    record = AttendanceRecord.query.filter_by(session_id=rs.attendance_session_id,
                                              student_id=chosen_student_id).one()
    verify(rs, record, "confirm_ai", actor, "Chosen from several possible matches")
    result.student_id = chosen_student_id
    result.resolved = True
    db.session.commit()


def finalize(rs: RecognitionSession, actor: User):
    """Submit the reviewed attendance. Only succeeds when every uncertain match has a decision."""
    pending = unresolved_results(rs)
    if pending:
        raise FaceError(f"{len(pending)} uncertain match(es) still need a decision on the review screen.")
    try:
        submit_attendance(rs.attendance_session, actor.faculty_profile.id)
    except AttendanceError as exc:
        raise FaceError(str(exc))
    rs.status = "submitted"
    rs.stopped_at = utcnow()
    _audit(actor, "attendance.submit_camera", f"session={rs.attendance_session_id}")
    db.session.commit()


# ---------------------------------------------------------------- live status and review lists

def status_payload(rs: RecognitionSession, now: datetime | None = None) -> dict:
    now = now or utcnow()
    att_session = rs.attendance_session
    records = att_session.records
    total = len(records)
    pending = unresolved_results(rs)
    awaiting_ids = {r.student_id for r in pending if r.category == "suggest"}
    multiple_count = sum(1 for r in pending if r.category == "multiple")
    recognized = sum(1 for r in records if r.marked_by == "ai" and r.status != "unmarked")
    verified = sum(1 for r in records if r.marked_by in ("ai_verified", "manual_verification")
                   and r.status != "unmarked")
    not_detected = sum(1 for r in records if r.status == "unmarked" and r.student_id not in awaiting_ids)
    decided = sum(1 for r in records if r.status != "unmarked")
    age = (now - rs.last_frame_at).total_seconds() if rs.last_frame_at else None
    if rs.status != "active":
        camera = "stopped"
    elif age is None:
        camera = "waiting"
    elif age < 10:
        camera = "receiving"
    else:
        camera = "no frames"
    return {
        "ok": True,
        "recognition_status": rs.status,
        "camera": camera,
        "total_enrolled": total,
        "recognized": recognized,
        "verified": verified,
        "awaiting_verification": len(awaiting_ids) + multiple_count,
        "not_detected": not_detected,
        "unknown_faces": rs.last_unknown_count,
        "faces_in_frame": rs.last_face_count,
        "frames_processed": rs.frames_processed,
        "duplicates_ignored": rs.duplicates_ignored,
        "flags": rs.last_flags or "",
        "progress": round(100 * decided / total) if total else 0,
        "attendance_status": att_session.status,
    }


def review_lists(rs: RecognitionSession):
    att_session = rs.attendance_session
    period = att_session.period
    grace = get_int("grace_minutes")
    from ..models import ODRequest
    records = sorted(att_session.records, key=lambda r: r.student.roll_number)
    od_rows = ODRequest.query.filter(ODRequest.status == "approved",
                                     ODRequest.start_at <= datetime.combine(att_session.date, period.start_time),
                                     ODRequest.end_at >= datetime.combine(att_session.date, period.end_time)).all()
    od_ids = {od.student_id for od in od_rows}
    late = []
    for r in records:
        if r.arrival_time and r.status != "unmarked" and suggest_status(period.start_time, r.arrival_time, grace) == "late":
            late.append(r)
    pending = unresolved_results(rs)
    return {
        "auto": [r for r in records if r.marked_by == "ai" and r.status != "unmarked"],
        "verified": [r for r in records if r.marked_by in ("ai_verified", "manual_verification")
                     and r.status != "unmarked"],
        "uncertain": pending,
        "not_detected": [r for r in records if r.status == "unmarked"],
        "od": [r for r in records if r.student_id in od_ids],
        "late": late,
        "grace": grace,
        "total": len(records),
        "unresolved": len(pending),
    }
