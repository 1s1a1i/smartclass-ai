"""Camera attendance: faculty screens and the frame API.

Frames arrive from either:
  * the faculty member's browser (login + CSRF header), or
  * a classroom camera bridge (scripts/camera_bridge.py) holding this session's bridge token.
Frames are processed in memory and are never stored.
"""
from datetime import date

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf.csrf import ValidationError, validate_csrf

from ..extensions import csrf, db
from ..models import AttendanceRecord, Period, RecognitionResult, RecognitionSession, Student
from ..security import roles_required
from ..services import attendance_service as att
from ..services import face_engine as engine
from ..services import face_service as fs
from ..services.settings_service import get_int
from .faculty import _load_session
from .helpers import current_faculty

bp = Blueprint("camera", __name__)
FACULTY = ("faculty", "coordinator")


def _owned(rs_id) -> RecognitionSession:
    rs = db.get_or_404(RecognitionSession, rs_id)
    if rs.faculty_id != current_faculty().id:
        abort(403)
    return rs


def _live_url(rs):
    return url_for("camera.open_camera", period_id=rs.attendance_session.period_id)


def _review_url(rs):
    return url_for("camera.review", rs_id=rs.id)


def _safe_next(rs, default):
    """Only return to the camera or review page of this same class (prevents open redirects)."""
    target = request.form.get("next", "")
    allowed = (_live_url(rs), _review_url(rs))
    return target if target in allowed else default


# ---------------------------------------------------------------- faculty pages

@bp.route("/faculty/camera/<int:period_id>")
@roles_required(*FACULTY)
def open_camera(period_id):
    period = db.get_or_404(Period, period_id)
    faculty = current_faculty()
    if period.faculty_id != faculty.id:
        abort(403)
    today = date.today()
    if period.day_of_week != today.weekday():
        flash("Camera attendance is available only for classes scheduled today.", "warning")
        return redirect(url_for("faculty.dashboard"))
    try:
        sess = _load_session(period, today)
    except att.AttendanceError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("faculty.dashboard"))
    rs = fs.get_or_create_recognition(sess, faculty.id)
    if rs.status == "submitted":
        flash("Attendance for this class is already submitted.", "info")
        return redirect(url_for("faculty.attendance", period_id=period.id, date=today.isoformat()))
    ready, engine_message = engine.status()
    return render_template("faculty/camera.html", rs=rs, period=period, session=sess, day=today,
                           ready=ready, engine_message=engine_message, grace=get_int("grace_minutes"),
                           thresholds=fs.thresholds(), **_panel_context(rs, _live_url(rs)))


@bp.route("/faculty/camera/<int:rs_id>/start", methods=["POST"])
@roles_required(*FACULTY)
def start(rs_id):
    rs = _owned(rs_id)
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    try:
        fs.start(rs)
        if wants_json:
            return jsonify({"ok": True, "recognition_status": rs.status})
        flash("Camera recognition resumed.", "success")
    except fs.FaceError as exc:
        if wants_json:
            return jsonify({"ok": False, "error": str(exc)}), 409
        flash(str(exc), "danger")
    return redirect(url_for("camera.open_camera", period_id=rs.attendance_session.period_id))


@bp.route("/faculty/camera/<int:rs_id>/stop", methods=["POST"])
@roles_required(*FACULTY)
def stop(rs_id):
    rs = _owned(rs_id)
    fs.stop(rs)
    return jsonify({"ok": True, "recognition_status": rs.status})


@bp.route("/faculty/camera/<int:rs_id>/bridge-token", methods=["POST"])
@roles_required(*FACULTY)
def bridge_token(rs_id):
    rs = _owned(rs_id)
    token = fs.new_bridge_token(rs)
    return jsonify({"ok": True, "token": token, "session_id": rs.id,
                    "frame_url": url_for("camera.frame_api", rs_id=rs.id, _external=True)})


def _panel_context(rs, next_url):
    """Review lists plus the candidate students for every uncertain item (for names on screen)."""
    lists = fs.review_lists(rs)
    candidates = {}
    for r in lists["uncertain"]:
        if r.category == "multiple":
            ids = [int(x) for x in (r.candidate_ids or "").split(",") if x.isdigit()]
            candidates[r.id] = Student.query.filter(Student.id.in_(ids)).order_by(Student.roll_number).all() if ids else []
        elif r.student is not None:
            candidates[r.id] = [r.student]
    records = {r.student_id: r for r in rs.attendance_session.records}
    return {"lists": lists, "candidates": candidates, "records": records, "next_url": next_url}


@bp.route("/faculty/camera/<int:rs_id>/panel")
@roles_required(*FACULTY)
def panel(rs_id):
    rs = _owned(rs_id)
    where = _review_url(rs) if request.args.get("where") == "review" else _live_url(rs)
    return render_template("faculty/_camera_panel.html", rs=rs, period=rs.attendance_session.period,
                           **_panel_context(rs, where))


@bp.route("/faculty/camera/<int:rs_id>/review")
@roles_required(*FACULTY)
def review(rs_id):
    rs = _owned(rs_id)
    return render_template("faculty/camera_review.html", rs=rs, period=rs.attendance_session.period,
                           session=rs.attendance_session, **_panel_context(rs, _review_url(rs)))


@bp.route("/faculty/camera/<int:rs_id>/verify/<int:record_id>", methods=["POST"])
@roles_required(*FACULTY)
def verify(rs_id, record_id):
    rs = _owned(rs_id)
    record = db.get_or_404(AttendanceRecord, record_id)
    if record.session_id != rs.attendance_session_id:
        abort(404)
    back = _safe_next(rs, _review_url(rs))
    try:
        fs.verify(rs, record, request.form.get("action", ""), current_user, request.form.get("remarks"))
        flash(f"Saved for {record.student.name}.", "success")
    except fs.FaceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(back)


@bp.route("/faculty/camera/<int:rs_id>/resolve/<int:result_id>", methods=["POST"])
@roles_required(*FACULTY)
def resolve(rs_id, result_id):
    rs = _owned(rs_id)
    result = db.get_or_404(RecognitionResult, result_id)
    if result.recognition_session_id != rs.id:
        abort(404)
    choice = request.form.get("student_id", "")
    try:
        fs.resolve_multiple(rs, result, int(choice) if choice.isdigit() else None, current_user)
        flash("Decision saved.", "success")
    except (fs.FaceError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("camera.review", rs_id=rs.id))


@bp.route("/faculty/camera/<int:rs_id>/submit", methods=["POST"])
@roles_required(*FACULTY)
def submit(rs_id):
    rs = _owned(rs_id)
    try:
        fs.finalize(rs, current_user)
        flash("Attendance submitted. Dashboards and reports are updated.", "success")
        return redirect(url_for("faculty.attendance", period_id=rs.attendance_session.period_id,
                                date=rs.attendance_session.date.isoformat()))
    except fs.FaceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("camera.review", rs_id=rs.id))


# ---------------------------------------------------------------- JSON API

def _frame_caller(rs_id):
    """Authorize a frame or status call. Returns the RecognitionSession or raises a response."""
    rs = db.session.get(RecognitionSession, rs_id)
    if rs is None:
        return None, (jsonify({"ok": False, "error": "Recognition session not found."}), 404)
    token = request.headers.get("X-Bridge-Token", "")
    if token:
        if not fs.check_bridge_token(rs, token):
            return None, (jsonify({"ok": False, "error": "Invalid bridge token."}), 403)
        return rs, None
    if not current_user.is_authenticated or current_user.role not in FACULTY:
        return None, (jsonify({"ok": False, "error": "Sign in as faculty to use the camera."}), 401)
    try:
        validate_csrf(request.headers.get("X-CSRFToken", ""))
    except ValidationError:
        return None, (jsonify({"ok": False, "error": "Security token expired. Reload the page."}), 400)
    if rs.faculty_id != current_user.faculty_profile.id:
        return None, (jsonify({"ok": False, "error": "This class belongs to another faculty member."}), 403)
    return rs, None


@bp.route("/api/recognition/<int:rs_id>/frame", methods=["POST"])
@csrf.exempt  # CSRF is checked manually in _frame_caller (browser) or replaced by the bridge token
def frame_api(rs_id):
    rs, error = _frame_caller(rs_id)
    if error:
        return error
    if "frame" in request.files:
        data = request.files["frame"].read()
    else:
        data = request.get_data()
    if not data:
        return jsonify({"ok": False, "error": "No frame received."}), 400
    try:
        result = fs.process_frame(rs, data)
    except fs.FaceError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc), "recognition_status": rs.status}), 409
    return jsonify(result)


@bp.route("/api/recognition/<int:rs_id>/status")
@login_required
def status_api(rs_id):
    rs = db.session.get(RecognitionSession, rs_id)
    if rs is None or current_user.role not in FACULTY or rs.faculty_id != current_user.faculty_profile.id:
        return jsonify({"ok": False, "error": "Not available."}), 403
    return jsonify(fs.status_payload(rs))
