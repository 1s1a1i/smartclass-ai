import os
from datetime import date, datetime

from flask import (Blueprint, current_app, flash, redirect, render_template, request,
                   send_file, url_for)
from flask_login import current_user

from ..extensions import db
from ..models import (AttendanceRecord, AttendanceSession, AuditLog, Classroom, Department,
                      Faculty, Holiday, ODRequest, PermissionRequest, Period, Section, Student,
                      Subject, User)
from ..security import roles_required, save_upload
from ..services import import_service
from ..services.settings_service import DEFAULTS, get_setting, set_setting
from ..services.user_service import UserError, create_faculty, create_student, generate_temp_password
from .helpers import parse_date

bp = Blueprint("admin", __name__, url_prefix="/admin")
ADMIN = ("admin",)


def _safe_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@bp.route("/")
@roles_required(*ADMIN)
def dashboard():
    today = date.today()
    today_sessions = (AttendanceSession.query.filter_by(date=today).all())
    submitted = sum(1 for s in today_sessions if s.status == "submitted")
    scheduled_today = Period.query.filter_by(day_of_week=today.weekday()).count()
    counts = {"students": Student.query.filter_by(enrollment_active=True).count(),
              "faculty": Faculty.query.count(),
              "departments": Department.query.count(),
              "classrooms": Classroom.query.count(),
              "pending_od": ODRequest.query.filter_by(status="pending").count(),
              "pending_permissions": PermissionRequest.query.filter_by(status="pending").count(),
              "sessions_submitted": submitted,
              "sessions_pending": max(scheduled_today - submitted, 0)}
    return render_template("admin/dashboard.html", counts=counts, today=today)


# ------------------------------------------------------------------ academic structure

@bp.route("/departments", methods=["GET", "POST"])
@roles_required(*ADMIN)
def departments():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        if not code or not name:
            flash("Department code and name are required.", "danger")
        elif Department.query.filter((Department.code == code) | (Department.name == name)).first():
            flash("A department with that code or name already exists.", "danger")
        else:
            db.session.add(Department(code=code, name=name))
            db.session.commit()
            flash(f"Department {code} created.", "success")
        return redirect(url_for("admin.departments"))
    return render_template("admin/departments.html", departments=Department.query.order_by(Department.code).all())


@bp.route("/sections", methods=["GET", "POST"])
@roles_required(*ADMIN)
def sections():
    if request.method == "POST":
        dept_id = _safe_int(request.form.get("department_id"))
        year = _safe_int(request.form.get("year"))
        semester = _safe_int(request.form.get("semester"))
        name = (request.form.get("name") or "").strip().upper()
        coord_id = _safe_int(request.form.get("coordinator_id"))
        if not all([dept_id, year, semester, name]):
            flash("Department, year, semester and section name are required.", "danger")
        elif not (1 <= year <= 4) or not (1 <= semester <= 8):
            flash("Year must be 1-4 and semester 1-8.", "danger")
        elif Section.query.filter_by(department_id=dept_id, year=year, semester=semester, name=name).first():
            flash("That section already exists.", "danger")
        else:
            db.session.add(Section(department_id=dept_id, year=year, semester=semester, name=name,
                                   coordinator_id=coord_id))
            db.session.commit()
            flash("Section created.", "success")
        return redirect(url_for("admin.sections"))
    return render_template("admin/sections.html",
                           sections=Section.query.join(Department).order_by(Department.code, Section.year,
                                                                           Section.semester, Section.name).all(),
                           departments=Department.query.order_by(Department.code).all(),
                           faculty=Faculty.query.all())


@bp.route("/subjects", methods=["GET", "POST"])
@roles_required(*ADMIN)
def subjects():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        dept_id = _safe_int(request.form.get("department_id"))
        if not (code and name and dept_id):
            flash("Code, name and department are required.", "danger")
        elif Subject.query.filter_by(code=code).first():
            flash("That subject code already exists.", "danger")
        else:
            db.session.add(Subject(code=code, name=name, department_id=dept_id))
            db.session.commit()
            flash("Subject created.", "success")
        return redirect(url_for("admin.subjects"))
    return render_template("admin/subjects.html", subjects=Subject.query.order_by(Subject.code).all(),
                           departments=Department.query.order_by(Department.code).all())


@bp.route("/classrooms", methods=["GET", "POST"])
@roles_required(*ADMIN)
def classrooms():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        capacity = _safe_int(request.form.get("capacity"), 60)
        if not name:
            flash("Classroom name is required.", "danger")
        elif Classroom.query.filter_by(name=name).first():
            flash("A classroom with that name already exists.", "danger")
        else:
            db.session.add(Classroom(name=name, capacity=capacity,
                                     is_lab=request.form.get("is_lab") == "on"))
            db.session.commit()
            flash("Classroom saved.", "success")
        return redirect(url_for("admin.classrooms"))
    return render_template("admin/classrooms.html", classrooms=Classroom.query.order_by(Classroom.name).all())


@bp.route("/holidays", methods=["GET", "POST"])
@roles_required(*ADMIN)
def holidays():
    if request.method == "POST":
        try:
            day = parse_date(request.form.get("date"))
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.holidays"))
        name = (request.form.get("name") or "").strip()
        if not day or not name:
            flash("Date and name are required.", "danger")
        elif Holiday.query.filter_by(date=day).first():
            flash("A holiday already exists on that date.", "danger")
        else:
            db.session.add(Holiday(date=day, name=name))
            db.session.commit()
            flash("Holiday added. Sessions on this day are not counted.", "success")
        return redirect(url_for("admin.holidays"))
    return render_template("admin/holidays.html",
                           holidays=Holiday.query.order_by(Holiday.date).all())


@bp.route("/holidays/<int:holiday_id>/delete", methods=["POST"])
@roles_required(*ADMIN)
def delete_holiday(holiday_id):
    db.session.delete(db.get_or_404(Holiday, holiday_id))
    db.session.commit()
    flash("Holiday removed.", "info")
    return redirect(url_for("admin.holidays"))


@bp.route("/settings", methods=["GET", "POST"])
@roles_required(*ADMIN)
def settings():
    if request.method == "POST":
        errors = []
        for key in DEFAULTS:
            value = (request.form.get(key) or "").strip()
            if value == "":
                continue
            try:
                float(value)
            except ValueError:
                errors.append(f"{key} must be a number")
                continue
            set_setting(key, value)
        if errors:
            db.session.rollback()
            flash("; ".join(errors), "danger")
        else:
            db.session.add(AuditLog(actor_id=current_user.id, action="settings.update"))
            db.session.commit()
            flash("Attendance policy updated.", "success")
        return redirect(url_for("admin.settings"))
    values = {k: get_setting(k) for k in DEFAULTS}
    return render_template("admin/settings.html", values=values)


# ------------------------------------------------------------------ people

@bp.route("/faculty", methods=["GET", "POST"])
@roles_required(*ADMIN)
def faculty():
    if request.method == "POST":
        try:
            _, temp = create_faculty(
                username=request.form.get("username", ""),
                full_name=request.form.get("full_name", ""),
                employee_id=request.form.get("employee_id", "").strip().upper(),
                department_id=_safe_int(request.form.get("department_id")),
                designation=request.form.get("designation"),
                mobile=request.form.get("mobile"),
                email=(request.form.get("email") or "").strip() or None,
                role=request.form.get("role", "faculty"),
                actor_id=current_user.id)
            flash(f"Account created. Temporary password (shown once): {temp}", "success")
        except UserError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("admin.faculty"))
    return render_template("admin/faculty.html",
                           faculty=Faculty.query.join(User).order_by(User.full_name).all(),
                           hods=User.query.filter_by(role="hod").order_by(User.full_name).all(),
                           departments=Department.query.order_by(Department.code).all())


@bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@roles_required(*ADMIN)
def toggle_user(user_id):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You cannot deactivate your own account.", "danger")
    else:
        user.is_active_account = not user.is_active_account
        db.session.add(AuditLog(actor_id=current_user.id, action="user.toggle",
                                detail=f"{user.username}->{user.is_active_account}"))
        db.session.commit()
        flash(f"Account {'activated' if user.is_active_account else 'deactivated'}.", "success")
    return redirect(request.referrer or url_for("admin.faculty"))


@bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
@roles_required(*ADMIN)
def reset_password(user_id):
    user = db.get_or_404(User, user_id)
    temp = generate_temp_password()
    user.set_password(temp)
    user.must_change_password = True
    db.session.add(AuditLog(actor_id=current_user.id, action="user.reset_password", detail=user.username))
    db.session.commit()
    flash(f"Temporary password for {user.username} (shown once): {temp}", "warning")
    return redirect(request.referrer or url_for("admin.faculty"))


@bp.route("/students")
@roles_required(*ADMIN)
def students():
    q = Student.query.join(User).join(Section).join(Department)
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.filter((User.full_name.ilike(like)) | (Student.roll_number.ilike(like)))
    if request.args.get("department_id"):
        q = q.filter(Department.id == _safe_int(request.args["department_id"]))
    if request.args.get("year"):
        q = q.filter(Section.year == _safe_int(request.args["year"]))
    if request.args.get("section_id"):
        q = q.filter(Section.id == _safe_int(request.args["section_id"]))
    items = q.order_by(Student.roll_number).limit(500).all()
    return render_template("admin/students.html", students=items,
                           departments=Department.query.order_by(Department.code).all(),
                           sections=Section.query.join(Department).order_by(Department.code, Section.year,
                                                                           Section.name).all(),
                           args=request.args)


@bp.route("/students/new", methods=["POST"])
@roles_required(*ADMIN)
def create_student_route():
    section = db.session.get(Section, _safe_int(request.form.get("section_id"), 0))
    if section is None:
        flash("Choose a valid section.", "danger")
        return redirect(url_for("admin.students"))
    try:
        email = (request.form.get("email") or "").strip() or None
        _, temp = create_student(
            roll_number=request.form.get("roll_number", ""),
            full_name=request.form.get("full_name", ""),
            section=section, email=email,
            mobile=request.form.get("mobile"), parent_contact=request.form.get("parent_contact"),
            actor_id=current_user.id)
        flash(f"Student created. Temporary password (shown once): {temp}", "success")
    except UserError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("admin.students"))


@bp.route("/students/<int:student_id>", methods=["GET", "POST"])
@roles_required(*ADMIN)
def student_detail(student_id):
    student = db.get_or_404(Student, student_id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "toggle_enrollment":
            student.enrollment_active = not student.enrollment_active
            flash("Enrollment status updated.", "success")
        elif action == "face_consent":
            student.face_consent = request.form.get("consent") == "on"
            flash("Face recognition consent updated.", "success")
        elif action == "photo":
            try:
                stored = save_upload(request.files.get("photo"), "photos")
            except ValueError as exc:
                flash(str(exc), "danger")
                return redirect(url_for("admin.student_detail", student_id=student.id))
            if stored:
                student.photo_filename = stored
                flash("Photograph uploaded.", "success")
        db.session.add(AuditLog(actor_id=current_user.id, action=f"student.{action}", detail=str(student.id)))
        db.session.commit()
        return redirect(url_for("admin.student_detail", student_id=student.id))
    from ..services.attendance_service import attendance_summary, subject_breakdown
    history = (AttendanceRecord.query.filter_by(student_id=student.id)
               .join(AttendanceSession).order_by(AttendanceSession.date.desc()).limit(60).all())
    return render_template("admin/student_detail.html", student=student,
                           summary=attendance_summary(student.id),
                           breakdown=subject_breakdown(student.id), history=history)


@bp.route("/students/<int:student_id>/photo")
@roles_required(*ADMIN, "faculty", "hod", "coordinator")
def student_photo(student_id):
    student = db.get_or_404(Student, student_id)
    if not student.photo_filename:
        return redirect(url_for("static", filename="icons/avatar.svg"))
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], student.photo_filename)
    return send_file(path)


@bp.route("/students/import", methods=["GET", "POST"])
@roles_required(*ADMIN)
def import_students():
    if request.method == "POST":
        upload = request.files.get("file")
        if not upload or not upload.filename.lower().endswith(".xlsx"):
            flash("Upload an .xlsx file. Download the template to see the required columns.", "danger")
            return redirect(url_for("admin.import_students"))
        try:
            rows = import_service.validate_rows(import_service.parse_workbook(upload.read()))
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.import_students"))
        valid = [r for r in rows if not r.errors]
        return render_template("admin/import_preview.html", rows=rows, valid_count=len(valid),
                               token=import_service.encode_preview(rows))
    return render_template("admin/import.html")


@bp.route("/students/import/confirm", methods=["POST"])
@roles_required(*ADMIN)
def confirm_import():
    try:
        payload = import_service.decode_preview(request.form.get("token", ""))
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin.import_students"))
    if not payload:
        flash("There are no valid rows to import.", "warning")
        return redirect(url_for("admin.import_students"))
    try:
        created = import_service.commit_rows(payload, current_user.id)
    except Exception as exc:  # pragma: no cover - defensive; message is generic
        current_app.logger.exception("Import failed")
        flash("Import failed and nothing was saved. Check the file and try again.", "danger")
        return redirect(url_for("admin.import_students"))
    return render_template("admin/import_done.html", created=created)


@bp.route("/students/import/template")
@roles_required(*ADMIN)
def import_template():
    return send_file(import_service.build_template(), as_attachment=True,
                     download_name="smartclass_student_template.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/audit")
@roles_required(*ADMIN)
def audit():
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(300).all()
    return render_template("admin/audit.html", logs=logs)
