"""Camera attendance workflow.

Face DETECTION and EMBEDDING are replaced with fixed 128-number vectors in these tests, so the
workflow (marking, duplicates, verification, submission, permissions, storage) is tested end to end
without needing photographs. Real recognition accuracy is NOT measured here; see docs/FACE_RECOGNITION.md.
"""
import io
from datetime import date, datetime, time, timedelta

import numpy as np
import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (AttendanceRecord, AttendanceSession, FaceEmbedding, FaceProfile, ManualVerification,
                        Period, RecognitionResult, RecognitionSession, Student)
from app.services import attendance_service as att
from app.services import face_engine as engine
from app.services import face_service as fs
from app.services.report_service import build_rows
from tests.conftest import login
from tests.conftest import monday_weeks_ago

DIM = 128


def unit(i, scale=1.0):
    v = np.zeros(DIM)
    v[i] = scale
    return v


class Face:
    """Stand-in for face_engine.Observation."""
    def __init__(self, encoding, width=160, blur=500.0, top=100, left=100):
        self.encoding = np.asarray(encoding, dtype=np.float64)
        self.width = width
        self.top, self.left = top, left
        self.right, self.bottom = left + width, top + width
        self.blur = blur

    @property
    def box(self):
        return [self.top, self.right, self.bottom, self.left]


@pytest.fixture()
def faces(monkeypatch):
    """Set the faces the 'detector' returns for the next frame. Default: no faces."""
    state = {"faces": [], "calls": 0}

    def fake_detect(rgb, upsample=1):
        state["calls"] += 1
        return list(state["faces"])

    monkeypatch.setattr(engine, "detect", fake_detect)
    return state


def jpeg(value=128):
    cv2 = pytest.importorskip("cv2")
    img = np.full((480, 640, 3), value, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    return buf.tobytes()


@pytest.fixture()
def registered(app, ids):
    """Register the three seeded students with well-separated vectors: CSE01=e0, CSE02=e1, CSE03=e2."""
    for student, axis in zip(ids.students, [0, 1, 2]):
        profile = FaceProfile(student_id=student.id, stored_status="registered", consent_at=datetime.now(),
                              enrolled_at=datetime.now(), model_name=engine.MODEL_NAME)
        db.session.add(profile)
        db.session.flush()
        db.session.add(FaceEmbedding(profile_id=profile.id, vector=unit(axis).astype(np.float32).tobytes(),
                                     quality_score=500.0, image_filename="test/none.jpg"))
    db.session.commit()
    return {s.roll_number: s for s in ids.students}


@pytest.fixture()
def class_today(app, ids):
    """A period for the faculty member on today's weekday, so the camera page can open."""
    today = date.today()
    p = Period(day_of_week=today.weekday(), period_number=5, start_time=time(15, 0), end_time=time(16, 0),
               section_id=ids.section.id, subject_id=ids.subject2.id, faculty_id=ids.fac.id,
               classroom_id=ids.room2.id)
    db.session.add(p)
    db.session.commit()
    return p


def open_recognition(ids, period=None, days_ago_weeks=0):
    """Attendance session + recognition session for the seeded period (or the given one)."""
    period = period or ids.period
    day = monday_weeks_ago(days_ago_weeks) if period.day_of_week == 0 else date.today()
    sess = att.get_or_create_session(period, day, ids.fac.id)
    rs = fs.get_or_create_recognition(sess, ids.fac.id)
    return sess, rs


def frame(client, rs, data=None, token=None):
    body = data if data is not None else jpeg()
    headers = {"X-Bridge-Token": token} if token else {"X-CSRFToken": csrf_of(client)}
    return client.post(f"/api/recognition/{rs.id}/frame", data=body, headers=headers,
                       content_type="image/jpeg")


def csrf_of(client):
    """Read a CSRF token from a page rendered for the logged-in user."""
    html = client.get("/faculty/").get_data(as_text=True)
    return html.split('name="csrf-token" content="')[1].split('"')[0]


def record_of(sess, student):
    return AttendanceRecord.query.filter_by(session_id=sess.id, student_id=student.id).one()


# ---------------------------------------------------------------- recognition outcomes

def test_one_student_recognized_and_marked_by_ai(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0) + 0.01)]
    r = frame(client, rs)
    assert r.status_code == 200
    body = r.get_json()
    assert body["faces"][0]["category"] == "auto"
    assert body["faces"][0]["label"] == "Recognized"
    rec = record_of(sess, registered["CSE01"])
    assert rec.status == "present" and rec.marked_by == "ai" and rec.confidence > 0
    assert rec.arrival_time is not None


def test_multiple_students_recognized_in_one_frame(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0)), Face(unit(1), left=400)]
    body = frame(client, rs).get_json()
    assert [f["category"] for f in body["faces"]] == ["auto", "auto"]
    assert record_of(sess, registered["CSE01"]).status == "present"
    assert record_of(sess, registered["CSE02"]).status == "present"
    assert record_of(sess, registered["CSE03"]).status == "unmarked"  # not seen: stays unmarked


def test_repeated_detection_is_ignored(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0))]
    frame(client, rs)
    second = frame(client, rs).get_json()
    assert second["faces"][0]["label"] == "Already recognized"
    rs = db.session.get(RecognitionSession, rs.id)
    assert rs.duplicates_ignored == 1
    assert RecognitionResult.query.filter_by(recognition_session_id=rs.id, category="auto").count() == 1


def test_unknown_person_is_not_added(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(9))]  # nobody enrolled looks like this
    body = frame(client, rs).get_json()
    assert body["faces"][0]["category"] == "unknown"
    assert "unknown face" in " ".join(body["messages"])
    assert all(r.status == "unmarked" for r in sess.records)


def test_borderline_match_waits_for_faculty(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(2) + 0.5 * unit(9))]  # distance 0.5 to CSE03: between auto and verify
    body = frame(client, rs).get_json()
    assert body["faces"][0]["category"] == "suggest"
    assert record_of(sess, registered["CSE03"]).status == "unmarked"
    pending = RecognitionResult.query.filter_by(recognition_session_id=rs.id, resolved=False).all()
    assert len(pending) == 1 and pending[0].student_id == registered["CSE03"].id
    # Faculty confirms: present, labelled as AI confirmed by faculty, and the decision is logged
    fac = ids.fac.user
    rec = record_of(sess, registered["CSE03"])
    fs.verify(rs, rec, "confirm_ai", fac, None)
    rec = record_of(sess, registered["CSE03"])
    assert rec.status == "present" and rec.marked_by == "ai_verified"
    assert ManualVerification.query.filter_by(attendance_record_id=rec.id, action="confirm_ai").count() == 1
    assert fs.unresolved_results(rs) == []


def test_multiple_possible_matches_need_manual_choice(client, ids, registered, faces, monkeypatch):
    login(client, "fac1", "Faculty@123")
    # Make CSE01 and CSE02 look almost identical (twins), then show a face between them
    twin = db.session.get(FaceProfile, registered["CSE02"].face_profile.id)
    twin.embeddings[0].vector = (unit(0) + 0.002 * unit(5)).astype(np.float32).tobytes()
    db.session.commit()
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0) + 0.001 * unit(7))]
    body = frame(client, rs).get_json()
    assert body["faces"][0]["category"] == "multiple"
    result = RecognitionResult.query.filter_by(recognition_session_id=rs.id, category="multiple").one()
    assert set(result.candidate_ids.split(",")) == {str(registered["CSE01"].id), str(registered["CSE02"].id)}
    assert record_of(sess, registered["CSE01"]).status == "unmarked"  # not guessed
    fs.resolve_multiple(rs, result, registered["CSE02"].id, ids.fac.user)
    assert record_of(sess, registered["CSE02"]).status == "present"
    assert record_of(sess, registered["CSE01"]).status == "unmarked"


def test_blurry_face_requests_another_scan(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0), blur=3.0)]
    body = frame(client, rs).get_json()
    assert body["faces"][0]["category"] == "retry"
    assert "blurry" in " ".join(body["messages"]).lower()
    assert record_of(sess, registered["CSE01"]).status == "unmarked"


def test_small_or_partial_face_requests_another_scan(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0), width=25)]
    body = frame(client, rs).get_json()
    assert body["faces"][0]["category"] == "retry"
    assert record_of(sess, registered["CSE01"]).status == "unmarked"


def test_low_light_skips_matching(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0))]
    body = frame(client, rs, data=jpeg(value=5)).get_json()
    assert faces["calls"] == 0 and body["faces"] == []
    assert "Low light" in body["messages"][0]
    assert record_of(sess, registered["CSE01"]).status == "unmarked"


def test_no_face_shows_the_required_message(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    body = frame(client, rs).get_json()
    assert "Face not clearly detected. Please retry or verify attendance manually." in body["messages"]
    assert all(r.status == "unmarked" for r in sess.records)  # never absent by missed detection


def test_faculty_decision_is_never_overridden_by_ai(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    att.save_draft(sess, {str(registered["CSE01"].id): {"status": "absent"}}, ids.fac.id)
    faces["faces"] = [Face(unit(0))]
    frame(client, rs)
    rec = record_of(sess, registered["CSE01"])
    assert rec.status == "absent" and rec.marked_by == "manual"


def test_late_arrival_is_recorded_and_listed(app, ids, registered, faces):
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0))]
    # Seeded period starts 09:00 with a 10 minute grace; 09:25 is late
    fs.process_frame(rs, jpeg(), now=datetime.combine(sess.date, time(9, 25)))
    rec = record_of(sess, registered["CSE01"])
    assert rec.arrival_time == time(9, 25)
    lists = fs.review_lists(rs)
    assert rec in lists["late"]


# ---------------------------------------------------------------- verification and submission

def test_verify_writes_history_and_marks_manual_verification(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    rec = record_of(sess, registered["CSE03"])
    r = client.post(f"/faculty/camera/{rs.id}/verify/{rec.id}",
                    data={"action": "od", "remarks": "On duty at the library",
                          "csrf_token": csrf_of(client)})
    assert r.status_code == 302
    rec = record_of(sess, registered["CSE03"])
    assert rec.status == "od" and rec.marked_by == "manual_verification"
    assert rec.remarks == "On duty at the library"
    mv = ManualVerification.query.filter_by(attendance_record_id=rec.id).one()
    assert (mv.previous_status, mv.new_status, mv.verified_by_id) == ("unmarked", "od", ids.fac.user.id)


def test_other_faculty_cannot_verify_or_see_the_session(client, ids, registered, faces):
    sess, rs = open_recognition(ids)
    login(client, "fac2", "Faculty@123")
    rec = record_of(sess, registered["CSE01"])
    assert client.post(f"/faculty/camera/{rs.id}/verify/{rec.id}", data={"action": "present"}).status_code == 403
    assert client.get(f"/faculty/camera/{rs.id}/review").status_code == 403
    assert client.post(f"/api/recognition/{rs.id}/frame", data=jpeg(),
                       headers={"X-CSRFToken": csrf_of(client)}).status_code == 403


def test_submit_blocked_until_everyone_has_a_status(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0))]
    frame(client, rs)
    r = client.post(f"/faculty/camera/{rs.id}/submit", data={"csrf_token": csrf_of(client)}, follow_redirects=True)
    assert b"still unmarked" in r.data
    db.session.refresh(sess)
    assert sess.status == "draft"


def test_submit_blocked_by_unresolved_uncertain_match(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0)), Face(unit(1), left=400), Face(unit(2) + 0.5 * unit(9), left=700)]
    frame(client, rs)
    # Decide CSE01 and CSE02 but leave CSE03's borderline match open
    for student in (registered["CSE01"], registered["CSE02"]):
        fs.verify(rs, record_of(sess, student), "present", ids.fac.user)
    assert len(fs.unresolved_results(rs)) == 1
    with pytest.raises(fs.FaceError, match="uncertain"):
        fs.finalize(rs, ids.fac.user)


def test_full_workflow_saves_to_existing_tables_and_reports(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0)), Face(unit(1), left=400)]
    frame(client, rs)
    fs.verify(rs, record_of(sess, registered["CSE03"]), "absent", ids.fac.user, "Not in class")
    r = client.post(f"/faculty/camera/{rs.id}/submit", data={"csrf_token": csrf_of(client)})
    assert r.status_code == 302
    db.session.refresh(sess)
    rs = db.session.get(RecognitionSession, rs.id)
    assert sess.status == "submitted" and rs.status == "submitted"
    # Existing attendance engine and reports see the same records
    assert att.attendance_summary(registered["CSE01"].id)["percentage"] == 100.0
    assert att.attendance_summary(registered["CSE03"].id)["percentage"] == 0.0
    rows = build_rows(ids.fac.user, {})
    methods = {row[7]: row[-1] for row in rows}
    assert methods[registered["CSE01"].roll_number] == "AI camera"
    assert methods[registered["CSE03"].roll_number] == "Manual verification"
    # Frames are refused once submitted
    assert frame(client, rs).status_code == 409


def test_stop_and_start_control_recognition(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    token = csrf_of(client)
    assert client.post(f"/faculty/camera/{rs.id}/stop", headers={"X-CSRFToken": token}).get_json()["recognition_status"] == "stopped"
    faces["faces"] = [Face(unit(0))]
    r = frame(client, rs)
    assert r.status_code == 409 and "stopped" in r.get_json()["error"]
    started = client.post(f"/faculty/camera/{rs.id}/start", headers={"X-CSRFToken": token, "X-Requested-With": "fetch"})
    assert started.get_json()["recognition_status"] == "active"
    assert frame(client, rs).status_code == 200


# ---------------------------------------------------------------- authentication of the frame API

def test_frame_requires_login_or_bridge_token(client, ids, registered, faces):
    sess, rs = open_recognition(ids)
    assert client.post(f"/api/recognition/{rs.id}/frame", data=jpeg()).status_code == 401


def test_browser_frame_requires_csrf_header(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    r = client.post(f"/api/recognition/{rs.id}/frame", data=jpeg(), content_type="image/jpeg")
    assert r.status_code == 400


def test_bridge_token_accepts_frames_and_rejects_wrong_token(client, ids, registered, faces):
    sess, rs = open_recognition(ids)
    token = fs.new_bridge_token(rs)
    faces["faces"] = [Face(unit(1))]
    assert frame(client, rs, token=token).status_code == 200
    assert record_of(sess, registered["CSE02"]).marked_by == "ai"
    assert frame(client, rs, token="wrong").status_code == 403


def test_bridge_token_is_stored_hashed(ids):
    sess, rs = open_recognition(ids)
    token = fs.new_bridge_token(rs)
    assert token not in (rs.bridge_token_hash or "")
    assert len(rs.bridge_token_hash) == 64


def test_status_endpoint_reports_live_counts(client, ids, registered, faces):
    login(client, "fac1", "Faculty@123")
    sess, rs = open_recognition(ids)
    faces["faces"] = [Face(unit(0))]
    frame(client, rs)
    body = client.get(f"/api/recognition/{rs.id}/status").get_json()
    assert body["total_enrolled"] == 3 and body["recognized"] == 1
    assert body["not_detected"] == 2 and body["camera"] == "receiving"
    assert body["progress"] == 33


# ---------------------------------------------------------------- database guarantees

def test_one_recognition_session_per_attendance_session(ids):
    sess, rs = open_recognition(ids)
    db.session.add(RecognitionSession(attendance_session_id=sess.id, faculty_id=ids.fac.id, status="active"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_one_attendance_record_per_student_still_enforced(ids):
    sess, _ = open_recognition(ids)
    db.session.add(AttendanceRecord(session_id=sess.id, student_id=ids.students[0].id, status="present"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


# ---------------------------------------------------------------- registration lifecycle

def test_profile_status_labels(app, ids, registered):
    p = registered["CSE01"].face_profile
    assert fs.profile_status(p) == "registered"
    p.stored_status = "reenroll"
    assert fs.profile_status(p) == "reenroll"
    p.stored_status = "registered"
    p.model_name = "old-model"
    assert fs.profile_status(p) == "reenroll"
    assert fs.profile_status(None) == "pending"


def test_flagged_student_is_no_longer_matched(client, ids, registered, faces):
    from app.models import User
    sess, rs = open_recognition(ids)
    fs.flag_reenroll(registered["CSE01"], "Changed appearance", User.query.filter_by(role="admin").one())
    faces["faces"] = [Face(unit(0))]
    body = fs.process_frame(rs, jpeg())
    assert body["faces"][0]["category"] == "unknown"


def test_delete_profile_removes_embeddings(app, ids, registered):
    from app.models import User
    admin = User.query.filter_by(role="admin").one()
    fs.delete_profile(registered["CSE02"], admin)
    assert FaceEmbedding.query.count() == 2
    assert Student.query.filter_by(roll_number="CSE02").count() == 1  # student record is kept
    assert fs.profile_status(registered["CSE02"].face_profile) == "pending"


def test_enrollment_with_fake_engine_registers_three_photos(app, ids, monkeypatch):
    from app.models import User
    monkeypatch.setattr(engine, "status", lambda: (True, "ok"))
    face = Face(unit(3))
    monkeypatch.setattr(engine, "detect", lambda rgb, upsample=1: [face])
    admin = User.query.filter_by(role="admin").one()
    student = ids.students[0]
    files = [(f"p{i}.jpg", jpeg()) for i in range(3)]
    report = fs.enroll(student, files, admin, consent=True)
    assert report["status"] == "registered" and report["accepted"] == 3
    assert fs.profile_status(student.face_profile) == "registered"
    assert student.face_profile.consent_at is not None


def test_enrollment_rejects_photos_of_different_people(app, ids, monkeypatch):
    from app.models import User
    monkeypatch.setattr(engine, "status", lambda: (True, "ok"))
    seq = iter([Face(unit(3)), Face(unit(40)), Face(unit(3))])
    monkeypatch.setattr(engine, "detect", lambda rgb, upsample=1: [next(seq)])
    admin = User.query.filter_by(role="admin").one()
    report = fs.enroll(ids.students[0], [(f"p{i}.jpg", jpeg()) for i in range(3)], admin, consent=True)
    assert report["status"] == "pending" and "same person" in report["reason"]


def test_failed_reupload_keeps_existing_registration(app, ids, registered, monkeypatch):
    from app.models import User
    monkeypatch.setattr(engine, "status", lambda: (True, "ok"))
    monkeypatch.setattr(engine, "detect", lambda rgb, upsample=1: [])  # no faces in any photo
    admin = User.query.filter_by(role="admin").one()
    report = fs.enroll(registered["CSE01"], [("a.jpg", jpeg())], admin, consent=True)
    assert report["status"] == "pending"
    assert fs.profile_status(registered["CSE01"].face_profile) == "registered"
    assert len(registered["CSE01"].face_profile.embeddings) == 1


# ---------------------------------------------------------------- pages and privacy

def test_camera_page_opens_for_todays_class(client, ids, class_today, registered, faces):
    login(client, "fac1", "Faculty@123")
    r = client.get(f"/faculty/camera/{class_today.id}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Start Camera" in html and "Submit Attendance" in html and "Stop Camera" in html
    assert "Retry Detection" in html and "Manual Verification" in html
    assert "Recognition runs on this computer" in html


def test_camera_page_refuses_classes_not_scheduled_today(client, ids, registered):
    login(client, "fac1", "Faculty@123")
    tomorrow = (date.today().weekday() + 1) % 7
    other_day = Period(day_of_week=tomorrow, period_number=6, start_time=time(15, 0), end_time=time(16, 0),
                       section_id=ids.section.id, subject_id=ids.subject2.id, faculty_id=ids.fac.id,
                       classroom_id=ids.room2.id)
    db.session.add(other_day)
    db.session.commit()
    r = client.get(f"/faculty/camera/{other_day.id}", follow_redirects=True)
    assert b"only for classes scheduled today" in r.data


def test_faculty_dashboard_has_start_camera_button(client, ids, class_today):
    login(client, "fac1", "Faculty@123")
    html = client.get("/faculty/").get_data(as_text=True)
    assert "Start Camera Attendance" in html


def test_reference_photo_restricted_to_teachers_of_the_section(client, ids, registered):
    login(client, "fac2", "Faculty@123")  # not teaching section A
    assert client.get(f"/faces/{registered['CSE01'].id}/photo").status_code == 403


def test_admin_face_pages_render(client, ids, registered):
    login(client, "admin", "Admin@12345")
    assert client.get("/admin/faces").status_code == 200
    detail = client.get(f"/admin/faces/{registered['CSE01'].id}")
    assert detail.status_code == 200 and b"Registered" in detail.data
    assert b"consent" in detail.data.lower()
    assert b"ai_auto_distance" in client.get("/admin/settings").data


def test_students_cannot_open_face_pages(client, ids, registered):
    login(client, "cse01", "Student@123")
    assert client.get("/admin/faces").status_code == 403
    assert client.get("/faculty/camera/1").status_code in (302, 403)
