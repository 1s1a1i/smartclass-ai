from datetime import date, datetime, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import (AttendanceRecord, AttendanceSession, OD_CATEGORIES, ODRequest,
                      PERMISSION_TYPES, PermissionRequest, Period)
from ..security import roles_required, save_upload
from ..services import od_service
from ..services.attendance_service import (attendance_summary, classes_needed_to_reach,
                                           subject_breakdown)
from ..services.settings_service import get_float
from ..services.timetable_service import periods_for_section_on
from .helpers import current_student, parse_datetime_local

bp = Blueprint("student", __name__, url_prefix="/student")
STUDENT = ("student",)


@bp.route("/")
@roles_required(*STUDENT)
def dashboard():
    student = current_student()
    summary = attendance_summary(student.id)
    threshold = get_float("min_attendance")
    today = date.today()
    today_periods = periods_for_section_on(student.section_id, today)
    upcoming = []
    for offset in range(0, 7):
        day = today + timedelta(days=offset)
        for p in periods_for_section_on(student.section_id, day):
            if day > today or p.start_time >= datetime.now().time():
                upcoming.append((day, p))
        if len(upcoming) >= 6:
            break
    trend = _weekly_trend(student.id)
    counts = summary["counts"]
    target = request.args.get("target", type=float) or threshold
    needed = classes_needed_to_reach(student.id, target)
    return render_template(
        "student/dashboard.html", student=student, summary=summary, threshold=threshold,
        breakdown=subject_breakdown(student.id), today_periods=today_periods, upcoming=upcoming[:6],
        trend=trend, counts=counts, target=target, needed=needed, today=today,
        shortage=(summary["percentage"] is not None and summary["percentage"] < threshold))


def _weekly_trend(student_id):
    """Attendance percentage per ISO week for the last 8 weeks (None where nothing was conducted)."""
    today = date.today()
    out = []
    for w in range(7, -1, -1):
        start = today - timedelta(days=today.weekday() + 7 * w)
        end = start + timedelta(days=6)
        s = attendance_summary(student_id, date_from=start, date_to=end)
        out.append({"label": start.strftime("%d %b"), "percentage": s["percentage"]})
    return out


@bp.route("/history")
@roles_required(*STUDENT)
def history():
    student = current_student()
    rows = (db.session.query(AttendanceRecord, AttendanceSession, Period)
            .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
            .join(Period, AttendanceSession.period_id == Period.id)
            .filter(AttendanceRecord.student_id == student.id,
                    AttendanceSession.status == "submitted")
            .order_by(AttendanceSession.date.desc(), Period.start_time).limit(300).all())
    return render_template("student/history.html", rows=rows)


@bp.route("/od", methods=["GET", "POST"])
@roles_required(*STUDENT)
def od():
    student = current_student()
    if request.method == "POST":
        try:
            start_at = parse_datetime_local(request.form.get("start_at"))
            end_at = parse_datetime_local(request.form.get("end_at"))
            if not start_at or not end_at:
                raise ValueError("Start and end date/time are required.")
            document = None
            upload = request.files.get("document")
            if upload and upload.filename:
                document = save_upload(upload, "od_documents")
            category = request.form.get("category", "Other")
            if category not in OD_CATEGORIES:
                raise ValueError("Choose a valid OD category.")
            od_service.create_request(student, {
                "category": category,
                "event_name": (request.form.get("event_name") or "").strip()[:200],
                "location": (request.form.get("location") or "").strip()[:200] or None,
                "reason": (request.form.get("reason") or "").strip() or None,
                "start_at": start_at, "end_at": end_at,
                "faculty_coordinator": (request.form.get("faculty_coordinator") or "").strip()[:120] or None,
                "document_filename": document,
            })
            flash("OD request submitted. It will be reviewed by your HOD.", "success")
            return redirect(url_for("student.od"))
        except (ValueError, od_service.ODError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    requests = ODRequest.query.filter_by(student_id=student.id).order_by(ODRequest.created_at.desc()).all()
    return render_template("student/od.html", requests=requests, categories=OD_CATEGORIES)


@bp.route("/permission", methods=["GET", "POST"])
@roles_required(*STUDENT)
def permission():
    student = current_student()
    today = date.today()
    periods = periods_for_section_on(student.section_id, today)
    if request.method == "POST":
        period = db.session.get(Period, request.form.get("period_id", type=int) or 0)
        ptype = request.form.get("permission_type", "Other")
        if period is None or period.section_id != student.section_id:
            flash("Choose one of today's classes.", "danger")
        elif ptype not in PERMISSION_TYPES:
            flash("Choose a valid permission type.", "danger")
        else:
            db.session.add(PermissionRequest(
                student_id=student.id, period_id=period.id, date=today, permission_type=ptype,
                reason=(request.form.get("reason") or "").strip()[:255], status="pending"))
            db.session.commit()
            flash("Permission requested. Your faculty will approve or reject it.", "success")
        return redirect(url_for("student.permission"))
    requests = (PermissionRequest.query.filter_by(student_id=student.id)
                .order_by(PermissionRequest.created_at.desc()).limit(100).all())
    return render_template("student/permission.html", requests=requests, periods=periods,
                           types=PERMISSION_TYPES)


@bp.route("/od/<int:od_id>/document")
@roles_required("student", "hod", "admin", "coordinator")
def od_document(od_id):
    """Supporting document for an OD request. Students may only open their own."""
    from flask import abort, current_app, send_file
    import os
    from flask_login import current_user as cu
    od = db.get_or_404(ODRequest, od_id)
    if cu.role == "student" and od.student.user_id != cu.id:
        abort(403)
    if not od.document_filename:
        abort(404)
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], od.document_filename)
    return send_file(path, as_attachment=True)
