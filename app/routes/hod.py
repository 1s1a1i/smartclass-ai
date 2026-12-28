from datetime import date, datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import (AttendanceSession, Classroom, Department, Faculty, Holiday, ODRequest,
                      Period, Section, Student, Subject, User)
from ..security import roles_required
from ..services import od_service
from ..services.attendance_service import attendance_summary
from ..services.settings_service import get_float
from ..services.timetable_service import find_conflicts
from .helpers import parse_time

bp = Blueprint("hod", __name__, url_prefix="/hod")
MANAGERS = ("hod", "admin")
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _dept_id():
    """HOD is scoped to their own department; admin sees everything (returns None)."""
    return current_user.department_id if current_user.role == "hod" else None


def _scoped_sections():
    q = Section.query
    if _dept_id():
        q = q.filter(Section.department_id == _dept_id())
    return q.join(Department).order_by(Department.code, Section.year, Section.semester, Section.name).all()


def _scoped_students():
    q = Student.query.join(Section)
    if _dept_id():
        q = q.filter(Section.department_id == _dept_id())
    return q


@bp.route("/")
@roles_required(*MANAGERS)
def dashboard():
    students = _scoped_students().filter(Student.enrollment_active.is_(True)).all()
    threshold = get_float("min_attendance")
    low = []
    for s in students:
        summary = attendance_summary(s.id)
        if summary["percentage"] is not None and summary["percentage"] < threshold:
            low.append({"student": s, "percentage": summary["percentage"]})
    low.sort(key=lambda x: x["percentage"])
    today = date.today()
    sections = _scoped_sections()
    section_ids = [s.id for s in sections]
    scheduled = Period.query.filter(Period.section_id.in_(section_ids),
                                    Period.day_of_week == today.weekday()).all() if section_ids else []
    submitted = {s.period_id for s in AttendanceSession.query.filter(
        AttendanceSession.date == today, AttendanceSession.status == "submitted").all()}
    missing = [p for p in scheduled if p.id not in submitted and p.start_time <= datetime.now().time()]
    pending_od = (ODRequest.query.join(Student).join(Section)
                  .filter(ODRequest.status == "pending", *([Section.department_id == _dept_id()] if _dept_id() else []))
                  .count())
    return render_template("hod/dashboard.html", low=low[:15], low_count=len(low), threshold=threshold,
                           missing=missing, pending_od=pending_od, today=today,
                           student_count=len(students), faculty_count=Faculty.query.filter(
                               *([Faculty.department_id == _dept_id()] if _dept_id() else [])).count())


# ------------------------------------------------------------------ timetable

@bp.route("/timetable", methods=["GET", "POST"])
@roles_required(*MANAGERS)
def timetable():
    sections = _scoped_sections()
    allowed_section_ids = {s.id for s in sections}
    if request.method == "POST":
        try:
            day = int(request.form.get("day_of_week", -1))
            start = parse_time(request.form.get("start_time"))
            end = parse_time(request.form.get("end_time"))
            section_id = int(request.form.get("section_id", 0))
            subject_id = int(request.form.get("subject_id", 0))
            faculty_id = int(request.form.get("faculty_id", 0))
            classroom_id = int(request.form.get("classroom_id", 0))
            number = int(request.form.get("period_number", 0))
        except ValueError as exc:
            flash(str(exc) if "format" in str(exc) else
                  "Please fill every timetable field with valid values.", "danger")
            return redirect(url_for("hod.timetable"))
        if section_id not in allowed_section_ids:
            abort(403)
        subject = db.session.get(Subject, subject_id)
        faculty = db.session.get(Faculty, faculty_id)
        if not start or not end or not subject or not faculty or not db.session.get(Classroom, classroom_id):
            flash("Select a valid subject, faculty member, classroom and times.", "danger")
        elif _dept_id() and (faculty.department_id != _dept_id() or subject.department_id != _dept_id()):
            flash("Subjects and faculty must belong to your department.", "danger")
        elif Period.query.filter_by(section_id=section_id, day_of_week=day, period_number=number).first():
            flash(f"Period {number} already exists for this section on {DAY_NAMES[day]}.", "danger")
        else:
            problems = find_conflicts(day, start, end, section_id, faculty_id, classroom_id)
            if problems:
                for p in problems:
                    flash(p, "danger")
            else:
                db.session.add(Period(day_of_week=day, period_number=number, start_time=start,
                                      end_time=end, section_id=section_id, subject_id=subject_id,
                                      faculty_id=faculty_id, classroom_id=classroom_id))
                db.session.commit()
                flash("Period added to the timetable.", "success")
        return redirect(url_for("hod.timetable", section_id=section_id))

    section_id = request.args.get("section_id", type=int)
    faculty_id = request.args.get("faculty_id", type=int)
    q = Period.query.join(Section)
    if _dept_id():
        q = q.filter(Section.department_id == _dept_id())
    if section_id:
        q = q.filter(Period.section_id == section_id)
    if faculty_id:
        q = q.filter(Period.faculty_id == faculty_id)
    periods = q.order_by(Period.day_of_week, Period.start_time).all()
    grouped = {d: [] for d in range(7)}
    for p in periods:
        grouped[p.day_of_week].append(p)
    subj_q = Subject.query
    fac_q = Faculty.query
    if _dept_id():
        subj_q = subj_q.filter(Subject.department_id == _dept_id())
        fac_q = fac_q.filter(Faculty.department_id == _dept_id())
    return render_template("hod/timetable.html", grouped=grouped, day_names=DAY_NAMES,
                           sections=sections, subjects=subj_q.order_by(Subject.code).all(),
                           faculty=fac_q.all(), classrooms=Classroom.query.order_by(Classroom.name).all(),
                           section_id=section_id, faculty_id=faculty_id)


@bp.route("/timetable/<int:period_id>/delete", methods=["POST"])
@roles_required(*MANAGERS)
def delete_period(period_id):
    period = db.get_or_404(Period, period_id)
    if _dept_id() and period.section.department_id != _dept_id():
        abort(403)
    if period.sessions:
        flash("This period already has attendance sessions and cannot be deleted.", "danger")
    else:
        db.session.delete(period)
        db.session.commit()
        flash("Period removed.", "info")
    return redirect(request.referrer or url_for("hod.timetable"))


# ------------------------------------------------------------------ OD approvals

@bp.route("/od")
@roles_required(*MANAGERS)
def od_queue():
    q = (ODRequest.query.join(Student).join(Section)
         .filter(ODRequest.status == "pending"))
    if _dept_id():
        q = q.filter(Section.department_id == _dept_id())
    items = q.order_by(ODRequest.start_at).all()
    return render_template("hod/od_queue.html", items=items)


@bp.route("/od/<int:od_id>/decide", methods=["POST"])
@roles_required(*MANAGERS)
def decide_od(od_id):
    od = db.get_or_404(ODRequest, od_id)
    if _dept_id() and od.student.section.department_id != _dept_id():
        abort(403)
    decision = request.form.get("decision")
    try:
        od_service.decide(od, decision, current_user, request.form.get("remarks"))
        flash(f"OD request {decision}.", "success")
    except od_service.ODError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("hod.od_queue"))
