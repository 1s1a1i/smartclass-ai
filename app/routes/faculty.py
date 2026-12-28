from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import (AttendanceRecord, AttendanceSession, ATTENDANCE_STATUSES, Holiday,
                      PERMISSION_TYPES, PermissionRequest, Period, Student)
from ..security import roles_required
from ..services import attendance_service as att
from ..services import permission_service as perm
from ..services.settings_service import get_int
from ..services.timetable_service import current_period, periods_for_faculty_on
from .helpers import current_faculty, parse_date, parse_time

bp = Blueprint("faculty", __name__, url_prefix="/faculty")
FACULTY = ("faculty", "coordinator")


def _load_session(period: Period, day: date):
    """Return the session for (period, day).

    Existing sessions are always viewable (faculty must see previous attendance). Creating a new
    session is restricted: no holidays, no future dates, and only inside the correction window.
    """
    existing = AttendanceSession.query.filter_by(period_id=period.id, date=day).first()
    if existing:
        return existing
    if Holiday.query.filter_by(date=day).first():
        raise att.AttendanceError("This date is a holiday. No attendance is taken.")
    if day > date.today():
        raise att.AttendanceError("Attendance cannot be taken for a future date.")
    if (date.today() - day).days > get_int("correction_window_days"):
        raise att.AttendanceError("This class was not recorded and the correction window for it has closed.")
    return att.get_or_create_session(period, day, current_faculty().id)


@bp.route("/")
@roles_required(*FACULTY)
def dashboard():
    faculty = current_faculty()
    today = date.today()
    periods = periods_for_faculty_on(faculty.id, today)
    sessions = {s.period_id: s for s in AttendanceSession.query.filter_by(date=today).all()}
    now_period, mode = current_period(faculty.id)
    rows = [{"period": p, "session": sessions.get(p.id)} for p in periods]
    pending_perms = (PermissionRequest.query.filter(PermissionRequest.status == "pending",
                     PermissionRequest.period_id.in_([p.id for p in periods] or [0])).count())
    return render_template("faculty/dashboard.html", rows=rows, today=today,
                           current=now_period, current_mode=mode, pending_perms=pending_perms)


@bp.route("/attendance/<int:period_id>", methods=["GET", "POST"])
@roles_required(*FACULTY)
def attendance(period_id):
    period = db.get_or_404(Period, period_id)
    faculty = current_faculty()
    if period.faculty_id != faculty.id:
        abort(403)
    try:
        day = parse_date(request.values.get("date"), default=date.today())
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("faculty.dashboard"))

    try:
        session_row = _load_session(period, day)
    except att.AttendanceError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("faculty.dashboard"))

    if request.method == "POST":
        action = request.form.get("action", "draft")
        updates = {}
        for record in session_row.records:
            sid = str(record.student_id)
            status = request.form.get(f"status_{sid}")
            if status is None:
                continue
            data = {"status": status, "remarks": request.form.get(f"remarks_{sid}", "")}
            arrival = request.form.get(f"arrival_{sid}", "").strip()
            try:
                data["arrival_time"] = parse_time(arrival) if arrival else None
            except ValueError as exc:
                flash(f"Arrival time for roll {record.student.roll_number}: {exc}", "danger")
                return redirect(url_for("faculty.attendance", period_id=period.id, date=day.isoformat()))
            updates[sid] = data
        try:
            if updates:
                att.save_draft(session_row, updates, faculty.id)
            if action == "submit":
                att.submit(session_row, faculty.id)
                flash("Attendance submitted. Analytics have been updated.", "success")
                return redirect(url_for("faculty.dashboard"))
            flash("Draft saved.", "success")
        except att.AttendanceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("faculty.attendance", period_id=period.id, date=day.isoformat()))

    grace = get_int("grace_minutes")
    records = (AttendanceRecord.query.join(Student)
               .filter(AttendanceRecord.session_id == session_row.id)
               .order_by(Student.roll_number).all())
    suggestions = {}
    for r in records:
        suggestions[r.id] = att.suggest_status(period.start_time, r.arrival_time, grace)
    return render_template("faculty/attendance.html", period=period, session=session_row, day=day,
                           records=records, statuses=ATTENDANCE_STATUSES, grace=grace,
                           suggestions=suggestions, today=date.today(),
                           correction_days=get_int("correction_window_days"))


@bp.route("/attendance/<int:period_id>/correct/<int:record_id>", methods=["POST"])
@roles_required(*FACULTY)
def correct(period_id, record_id):
    period = db.get_or_404(Period, period_id)
    faculty = current_faculty()
    if period.faculty_id != faculty.id:
        abort(403)
    record = db.get_or_404(AttendanceRecord, record_id)
    if record.session.period_id != period.id:
        abort(404)
    try:
        att.correct_record(record, request.form.get("status", ""), request.form.get("reason", ""),
                           current_user.id, faculty.id)
        flash("Correction saved and recorded in the history.", "success")
    except att.AttendanceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("faculty.attendance", period_id=period.id,
                            date=record.session.date.isoformat()))


@bp.route("/history")
@roles_required(*FACULTY)
def history():
    faculty = current_faculty()
    sessions = (AttendanceSession.query.join(Period).filter(Period.faculty_id == faculty.id)
                .order_by(AttendanceSession.date.desc(), Period.start_time).limit(200).all())
    return render_template("faculty/history.html", sessions=sessions)


# ------------------------------------------------------------------ permissions

@bp.route("/permissions", methods=["GET", "POST"])
@roles_required(*FACULTY)
def permissions():
    faculty = current_faculty()
    today = date.today()
    period_ids = [p.id for p in periods_for_faculty_on(faculty.id, today)]
    if request.method == "POST":
        action = request.form.get("action")
        req = db.session.get(PermissionRequest, request.form.get("request_id", type=int) or 0)
        if req is None or req.period.faculty_id != faculty.id:
            abort(404)
        now = datetime.now()
        try:
            if action == "approve":
                minutes = request.form.get("expected_minutes", type=int) or 10
                req.status = "approved"
                req.decided_by_id = faculty.id
                req.expected_return = now + timedelta(minutes=max(minutes, 1))
                from ..services.notification_service import notify
                notify(req.student.user_id, f"Your {req.permission_type} permission was approved.",
                       "/student/permission")
                db.session.commit()
                flash("Permission approved.", "success")
            elif action == "reject":
                req.status = "rejected"
                req.decided_by_id = faculty.id
                db.session.commit()
                flash("Permission rejected.", "info")
            elif action == "depart":
                perm.record_departure(req, now, faculty.id)
                flash(f"Departure recorded for {req.student.name}.", "success")
            elif action == "return":
                perm.record_return(req, now)
                flash(f"Return recorded. Time outside: {req.minutes_outside} minutes.", "success")
        except perm.PermissionError_ as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("faculty.permissions"))

    requests_today = (PermissionRequest.query.filter(PermissionRequest.period_id.in_(period_ids or [0]),
                                                     PermissionRequest.date == today)
                      .order_by(PermissionRequest.created_at.desc()).all())
    active = [r for r in requests_today if r.status == "approved" and r.departure_time and not r.return_time]
    overdue = [r for r in active if r.expected_return and r.expected_return < datetime.now()]
    return render_template("faculty/permissions.html", requests=requests_today, active=active,
                           overdue=overdue, periods=periods_for_faculty_on(faculty.id, today),
                           students=Student.query.filter_by(enrollment_active=True).all(),
                           types=PERMISSION_TYPES)


@bp.route("/permissions/new", methods=["POST"])
@roles_required(*FACULTY)
def create_permission():
    faculty = current_faculty()
    period = db.session.get(Period, request.form.get("period_id", type=int) or 0)
    student = db.session.get(Student, request.form.get("student_id", type=int) or 0)
    if period is None or period.faculty_id != faculty.id or student is None:
        flash("Choose a student and one of your periods.", "danger")
        return redirect(url_for("faculty.permissions"))
    if student.section_id != period.section_id:
        flash("That student is not in this class.", "danger")
        return redirect(url_for("faculty.permissions"))
    req = PermissionRequest(student_id=student.id, period_id=period.id, date=date.today(),
                            permission_type=request.form.get("permission_type", "Other"),
                            reason=(request.form.get("reason") or "")[:255],
                            status="approved", decided_by_id=faculty.id)
    db.session.add(req)
    db.session.commit()
    flash("Permission recorded. Mark departure when the student leaves.", "success")
    return redirect(url_for("faculty.permissions"))
