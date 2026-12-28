from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from ..models import Department, Faculty, Section, Student, Subject
from ..security import roles_required
from ..services import report_service
from .helpers import parse_date

bp = Blueprint("reports", __name__, url_prefix="/reports")
REPORT_ROLES = ("admin", "hod", "faculty", "coordinator")

FORMATS = {
    "csv": ("text/csv", report_service.to_csv),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", report_service.to_xlsx),
    "pdf": ("application/pdf", report_service.to_pdf),
}


def _filters_from_request():
    f = {}
    f["date_from"] = parse_date(request.args.get("date_from"))
    f["date_to"] = parse_date(request.args.get("date_to"))
    for key in ("department_id", "section_id", "subject_id", "faculty_id", "student_id"):
        value = request.args.get(key, type=int)
        if value:
            f[key] = value
    if request.args.get("status"):
        f["status"] = request.args.get("status")
    return f


@bp.route("/")
@roles_required(*REPORT_ROLES)
def index():
    return render_template(
        "reports/index.html",
        departments=Department.query.order_by(Department.code).all(),
        sections=Section.query.order_by(Section.name).all(),
        subjects=Subject.query.order_by(Subject.code).all(),
        faculty=Faculty.query.all(),
        statuses=["present", "absent", "late", "od", "permission"],
        args=request.args)


@bp.route("/export")
@roles_required(*REPORT_ROLES)
def export():
    fmt = request.args.get("format", "xlsx")
    if fmt not in FORMATS:
        flash("Unsupported export format.", "danger")
        return redirect(url_for("reports.index"))
    try:
        filters = _filters_from_request()
        rows = report_service.build_rows(current_user, filters)
    except (ValueError, PermissionError) as exc:
        flash(str(exc), "danger")
        return redirect(url_for("reports.index"))
    mimetype, builder = FORMATS[fmt]
    title = request.args.get("title") or "Attendance report"
    buf = builder(rows, title)
    return send_file(buf, mimetype=mimetype, as_attachment=True,
                     download_name=f"smartclass_attendance.{fmt}")
