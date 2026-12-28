"""JSON API used by the dashboards and the draft autosave. All routes enforce role checks."""
from ..timeutil import utcnow
from datetime import date, datetime, timedelta

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from ..extensions import db
from ..models import AttendanceRecord, AttendanceSession, Department, Period, Section, Student
from ..security import roles_required
from ..services import attendance_service as att
from ..services.attendance_service import attendance_summary, student_records
from .helpers import current_faculty, parse_time

bp = Blueprint("api", __name__, url_prefix="/api")


def _error(message, status):
    return jsonify({"ok": False, "error": message}), status


@bp.route("/attendance/<int:session_id>/draft", methods=["POST"])
@roles_required("faculty", "coordinator")
def save_draft(session_id):
    """Autosave endpoint. The server confirms every save; the client never shows success before this."""
    session_row = db.session.get(AttendanceSession, session_id)
    if session_row is None:
        return _error("Session not found.", 404)
    payload = request.get_json(silent=True) or {}
    raw = payload.get("updates", {})
    if not isinstance(raw, dict):
        return _error("updates must be an object keyed by student id.", 400)
    updates = {}
    try:
        for sid, data in raw.items():
            entry = {}
            if "status" in data:
                entry["status"] = data["status"]
            if "arrival_time" in data:
                entry["arrival_time"] = parse_time(data["arrival_time"] or None)
            if "remarks" in data:
                entry["remarks"] = data["remarks"]
            updates[str(int(sid))] = entry
        att.save_draft(session_row, updates, current_faculty().id)
    except (ValueError, TypeError) as exc:
        db.session.rollback()
        return _error(str(exc) or "Invalid draft data.", 400)
    except att.AttendanceError as exc:
        db.session.rollback()
        return _error(str(exc), 409)
    return jsonify({"ok": True, "saved_at": utcnow().isoformat() + "Z",
                    "session_id": session_row.id, "status": session_row.status})


@bp.route("/stats/admin")
@roles_required("admin")
def admin_stats():
    today = date.today()
    daily = []
    for offset in range(13, -1, -1):
        day = today - timedelta(days=offset)
        recs = (db.session.query(AttendanceRecord.status)
                .join(AttendanceSession).filter(AttendanceSession.date == day,
                                                AttendanceSession.status == "submitted").all())
        total = len(recs)
        credited = sum(1 for (s,) in recs if s in ("present", "late", "od", "permission"))
        daily.append({"date": day.isoformat(), "percentage": round(100 * credited / total, 2) if total else None})

    departments = []
    for dept in Department.query.order_by(Department.code).all():
        students = Student.query.join(Section).filter(Section.department_id == dept.id).all()
        pcts = [attendance_summary(s.id)["percentage"] for s in students]
        pcts = [p for p in pcts if p is not None]
        departments.append({"code": dept.code,
                            "percentage": round(sum(pcts) / len(pcts), 2) if pcts else None})

    today_rows = (db.session.query(AttendanceRecord.status).join(AttendanceSession)
                  .filter(AttendanceSession.date == today, AttendanceSession.status == "submitted").all())
    distribution = {}
    for (s,) in today_rows:
        distribution[s] = distribution.get(s, 0) + 1
    return jsonify({"ok": True, "daily": daily, "departments": departments,
                    "today_distribution": distribution})


@bp.route("/stats/student")
@roles_required("student")
def student_stats():
    student = current_user.student_profile
    summary = attendance_summary(student.id)
    return jsonify({"ok": True, "percentage": summary["percentage"], "eligible": summary["eligible"],
                    "credited": summary["credited"], "counts": summary["counts"]})
