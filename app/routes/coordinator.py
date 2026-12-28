from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import current_user

from ..models import PermissionRequest, Section, Student, AttendanceRecord, AttendanceSession
from ..security import roles_required
from ..services import notification_service
from ..services.attendance_service import attendance_summary
from ..services.settings_service import get_float
from ..extensions import db
from .helpers import current_faculty

bp = Blueprint("coordinator", __name__, url_prefix="/coordinator")
COORDINATOR = ("coordinator",)


def _my_sections():
    faculty = current_faculty()
    return Section.query.filter_by(coordinator_id=faculty.id).all()


@bp.route("/")
@roles_required(*COORDINATOR)
def dashboard():
    sections = _my_sections()
    threshold = get_float("min_attendance")
    since = date.today() - timedelta(days=30)
    rows, frequently_absent = [], []
    for section in sections:
        for student in Student.query.filter_by(section_id=section.id, enrollment_active=True).order_by(Student.roll_number):
            s = attendance_summary(student.id)
            absent_recent = (AttendanceRecord.query.join(AttendanceSession)
                             .filter(AttendanceRecord.student_id == student.id,
                                     AttendanceRecord.status == "absent",
                                     AttendanceSession.status == "submitted",
                                     AttendanceSession.date >= since).count())
            item = {"student": student, "summary": s, "absent_recent": absent_recent,
                    "short": s["percentage"] is not None and s["percentage"] < threshold}
            rows.append(item)
            if absent_recent >= 3:
                frequently_absent.append(item)
    pending = (PermissionRequest.query.join(Student)
               .filter(PermissionRequest.status == "pending",
                       Student.section_id.in_([s.id for s in sections] or [0])).all())
    return render_template("coordinator/dashboard.html", sections=sections, rows=rows,
                           frequently_absent=frequently_absent, pending=pending, threshold=threshold)


@bp.route("/notify-shortage", methods=["POST"])
@roles_required(*COORDINATOR)
def notify_shortage():
    threshold = get_float("min_attendance")
    count = 0
    for section in _my_sections():
        for student in Student.query.filter_by(section_id=section.id, enrollment_active=True):
            pct = attendance_summary(student.id)["percentage"]
            if pct is not None and pct < threshold:
                notification_service.notify(
                    student.user_id,
                    f"Your attendance is {pct}%, below the required {threshold:g}%.", "/student/")
                count += 1
    db.session.commit()
    flash(f"Shortage notifications sent to {count} student(s).", "success")
    return redirect(url_for("coordinator.dashboard"))
