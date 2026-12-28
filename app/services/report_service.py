"""Attendance report generation (XLSX, CSV, PDF) with role-scoped filters."""
import csv
import io
from datetime import date, datetime

from flask import current_app
from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from ..extensions import db
from ..models import (AttendanceRecord, AttendanceSession, Department, Faculty, Period, Section,
                      Student, Subject, User)
from .attendance_service import _credit_for  # shared credit policy

COLUMNS = ["Date", "Department", "Section", "Period", "Time", "Subject", "Faculty",
           "Roll number", "Student", "Status", "Arrival", "Remarks", "Marked by"]


MARKED_BY_LABELS = {"manual": "Manual", "ai": "AI camera", "ai_verified": "AI, confirmed by faculty",
                    "manual_verification": "Manual verification"}


def build_rows(user, filters: dict):
    """Return attendance rows for the report. Scope is enforced here, not in the UI."""
    q = (db.session.query(AttendanceRecord, AttendanceSession, Period, Student, Section, Department,
                          Subject, Faculty, User)
         .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
         .join(Period, AttendanceSession.period_id == Period.id)
         .join(Student, AttendanceRecord.student_id == Student.id)
         .join(User, Student.user_id == User.id)
         .join(Section, Period.section_id == Section.id)
         .join(Department, Section.department_id == Department.id)
         .join(Subject, Period.subject_id == Subject.id)
         .join(Faculty, Period.faculty_id == Faculty.id)
         .filter(AttendanceSession.status == "submitted", AttendanceRecord.status != "unmarked"))

    if user.role == "hod":
        q = q.filter(Department.id == user.department_id)
    elif user.role == "faculty":
        q = q.filter(Faculty.user_id == user.id)
    elif user.role == "coordinator":
        q = q.filter(Section.coordinator_id == user.faculty_profile.id)
    elif user.role != "admin":
        raise PermissionError("Reports are not available for your role.")

    if filters.get("date_from"):
        q = q.filter(AttendanceSession.date >= filters["date_from"])
    if filters.get("date_to"):
        q = q.filter(AttendanceSession.date <= filters["date_to"])
    if filters.get("department_id"):
        q = q.filter(Department.id == filters["department_id"])
    if filters.get("section_id"):
        q = q.filter(Section.id == filters["section_id"])
    if filters.get("subject_id"):
        q = q.filter(Subject.id == filters["subject_id"])
    if filters.get("faculty_id"):
        q = q.filter(Faculty.id == filters["faculty_id"])
    if filters.get("student_id"):
        q = q.filter(Student.id == filters["student_id"])
    if filters.get("status"):
        q = q.filter(AttendanceRecord.status == filters["status"])

    rows = []
    for rec, sess, per, stu, sec, dep, sub, fac, usr in q.order_by(AttendanceSession.date, Period.start_time,
                                                                   Student.roll_number).all():
        rows.append([sess.date.isoformat(), dep.code, sec.name, per.period_number,
                     f"{per.start_time:%H:%M}-{per.end_time:%H:%M}", sub.code, fac.name,
                     stu.roll_number, usr.full_name, rec.status,
                     rec.arrival_time.strftime("%H:%M") if rec.arrival_time else "",
                     rec.remarks or "", MARKED_BY_LABELS.get(rec.marked_by, rec.marked_by)])
    return rows


def summarize(rows):
    total = len(rows)
    credited = 0.0
    counts = {}
    for r in rows:
        status = r[9]
        counts[status] = counts.get(status, 0) + 1
        credited += _credit_for(status)
    pct = round(100 * credited / total, 2) if total else 0.0
    return {"total": total, "credited": round(credited, 2), "percentage": pct, "counts": counts}


def _header_lines(title, summary):
    return [current_app.config["COLLEGE_NAME"], title,
            f"Generated: {datetime.now():%d %b %Y %H:%M}",
            f"Records: {summary['total']}   Credited: {summary['credited']}   "
            f"Attendance: {summary['percentage']}%"]


def to_csv(rows, title):
    summary = summarize(rows)
    buf = io.StringIO()
    writer = csv.writer(buf)
    for line in _header_lines(title, summary):
        writer.writerow([line])
    writer.writerow([])
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return io.BytesIO(buf.getvalue().encode("utf-8-sig"))


def to_xlsx(rows, title):
    summary = summarize(rows)
    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"
    for line in _header_lines(title, summary):
        ws.append([line])
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"].font = Font(bold=True)
    ws.append([])
    ws.append(COLUMNS)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for col in ws.columns:
        width = max(len(str(c.value or "")) for c in col[:200]) + 2
        ws.column_dimensions[col[0].column_letter].width = min(width, 40)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def to_pdf(rows, title):
    summary = summarize(rows)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=24, rightMargin=24,
                            topMargin=24, bottomMargin=24)
    styles = getSampleStyleSheet()
    story = [Paragraph(f"<b>{line}</b>" if i < 2 else line, styles["Title" if i == 0 else "Normal"])
             for i, line in enumerate(_header_lines(title, summary))]
    story.append(Spacer(1, 12))
    table_rows = [COLUMNS] + rows
    table = Table(table_rows, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e1b4b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f0ff")]),
    ]))
    story.append(table)
    doc.build(story)
    buf.seek(0)
    return buf
