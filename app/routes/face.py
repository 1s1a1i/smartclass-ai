"""Admin face registration and restricted access to reference photographs."""
import os

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename

from ..extensions import db
from ..models import Department, Faculty, Period, Section, Student, User
from ..security import roles_required
from ..services import face_engine as engine
from ..services import face_service as fs
from ..services.settings_service import get_int

bp = Blueprint("face", __name__)


def _status_label(student):
    return fs.STATUS_LABELS[fs.profile_status(student.face_profile)]


@bp.route("/admin/faces")
@roles_required("admin")
def list_faces():
    q = Student.query.join(User).join(Section).join(Department)
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.filter((User.full_name.ilike(like)) | (Student.roll_number.ilike(like)))
    if request.args.get("section_id", type=int):
        q = q.filter(Section.id == request.args.get("section_id", type=int))
    students = q.order_by(Student.roll_number).limit(500).all()
    rows = []
    counts = {"registered": 0, "pending": 0, "reenroll": 0}
    for s in students:
        key = fs.profile_status(s.face_profile)
        counts[key] += 1
        rows.append({"student": s, "key": key, "label": fs.STATUS_LABELS[key],
                     "photos": len(s.face_profile.embeddings) if s.face_profile else 0})
    ready, message = engine.status()
    return render_template("admin/faces.html", rows=rows, counts=counts, ready=ready,
                           engine_message=message, search=search,
                           sections=Section.query.join(Department).order_by(Department.code, Section.year,
                                                                           Section.name).all(),
                           selected_section=request.args.get("section_id", type=int))


@bp.route("/admin/faces/<int:student_id>")
@roles_required("admin")
def face_detail(student_id):
    student = db.get_or_404(Student, student_id)
    profile = student.face_profile
    ready, message = engine.status()
    return render_template("admin/face_detail.html", student=student, profile=profile,
                           status_key=fs.profile_status(profile),
                           status_label=_status_label(student), ready=ready, engine_message=message,
                           needed=get_int("ai_min_enroll_images"),
                           reenroll_days=get_int("ai_reenroll_days"))


@bp.route("/admin/faces/<int:student_id>/enroll", methods=["POST"])
@roles_required("admin")
def enroll(student_id):
    student = db.get_or_404(Student, student_id)
    files = []
    for field in ("photos", "captures"):
        for upload in request.files.getlist(field):
            if upload and upload.filename:
                files.append((secure_filename(upload.filename) or "capture.jpg", upload.read()))
    consent = request.form.get("consent") == "on"
    try:
        report = fs.enroll(student, files, current_user, consent)
    except fs.FaceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("face.face_detail", student_id=student.id))
    if report["status"] == "registered":
        flash(report["reason"], "success")
    else:
        flash(f"Not registered. {report['reason']}", "warning")
    for problem in report["problems"][:8]:
        flash(f"{problem['file']}: {problem['problem']}", "danger")
    return redirect(url_for("face.face_detail", student_id=student.id))


@bp.route("/admin/faces/<int:student_id>/flag", methods=["POST"])
@roles_required("admin")
def flag(student_id):
    student = db.get_or_404(Student, student_id)
    try:
        fs.flag_reenroll(student, request.form.get("reason", ""), current_user)
        flash("Marked as Re-enrollment Required.", "info")
    except fs.FaceError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("face.face_detail", student_id=student.id))


@bp.route("/admin/faces/<int:student_id>/delete", methods=["POST"])
@roles_required("admin")
def delete(student_id):
    student = db.get_or_404(Student, student_id)
    try:
        fs.delete_profile(student, current_user)
        flash("Face profile and stored photographs deleted. The student record is unchanged.", "success")
    except fs.FaceError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("face.face_detail", student_id=student.id))


@bp.route("/faces/<int:student_id>/photo")
@roles_required("admin", "hod", "faculty", "coordinator")
def reference_photo(student_id):
    """Registered photograph. Only admins, the student's HOD, and faculty who teach that section see it."""
    student = db.get_or_404(Student, student_id)
    if current_user.role == "hod" and student.section.department_id != current_user.department_id:
        abort(403)
    if current_user.role in ("faculty", "coordinator"):
        fac = current_user.faculty_profile
        teaches = Period.query.filter_by(faculty_id=fac.id, section_id=student.section_id).first() is not None
        coordinates = student.section.coordinator_id == fac.id
        if not (teaches or coordinates):
            abort(403)
    path = fs.reference_photo_path(student)
    if not path or not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype="image/jpeg")
