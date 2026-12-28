"""Excel import for students: parse, validate and preview before anything is saved."""
import base64
import io
import json
import secrets
from dataclasses import asdict, dataclass, field

from openpyxl import Workbook, load_workbook

from ..extensions import db
from ..models import Department, Section, Student, User

TEMPLATE_HEADERS = ["roll_number", "full_name", "department_code", "year", "semester",
                    "section", "email", "mobile", "parent_contact", "student_code"]
REQUIRED = ["roll_number", "full_name", "department_code", "year", "semester", "section"]


@dataclass
class RowResult:
    line: int
    data: dict
    errors: list = field(default_factory=list)


def build_template() -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "students"
    ws.append(TEMPLATE_HEADERS)
    ws.append(["23CS001", "Sample Student", "CSE", 2, 3, "A", "sample@example.edu",
               "9000000001", "9000000002", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def parse_workbook(file_bytes: bytes) -> list[RowResult]:
    try:
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception:
        raise ValueError("The file could not be read. Upload a valid .xlsx workbook.")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("The workbook is empty.")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    missing = [h for h in REQUIRED if h not in headers]
    if missing:
        raise ValueError("Missing required column(s): " + ", ".join(missing))

    results, seen_rolls = [], set()
    for idx, raw in enumerate(rows[1:], start=2):
        if all(v is None or str(v).strip() == "" for v in raw):
            continue
        data = {h: (str(raw[i]).strip() if i < len(raw) and raw[i] is not None else "")
                for i, h in enumerate(headers) if h}
        result = RowResult(line=idx, data=data)
        for col in REQUIRED:
            if not data.get(col):
                result.errors.append(f"'{col}' is required")
        roll = data.get("roll_number", "").upper()
        if roll and roll in seen_rolls:
            result.errors.append("duplicate roll number in this file")
        seen_rolls.add(roll)
        results.append(result)
    return results


def validate_rows(rows: list[RowResult]) -> list[RowResult]:
    """Check each row against the database (departments, sections, existing roll numbers)."""
    departments = {d.code.upper(): d for d in Department.query.all()}
    for row in rows:
        d = row.data
        if not d.get("roll_number"):
            continue
        dept = departments.get(d.get("department_code", "").upper())
        if dept is None and d.get("department_code"):
            row.errors.append(f"unknown department '{d['department_code']}'")
            continue
        try:
            year, semester = int(float(d["year"])), int(float(d["semester"]))
            if not (1 <= year <= 4) or not (1 <= semester <= 8):
                row.errors.append("year must be 1-4 and semester 1-8")
        except (ValueError, KeyError):
            row.errors.append("year and semester must be numbers")
            continue
        section = Section.query.filter_by(department_id=dept.id, year=year, semester=semester,
                                          name=d["section"].upper()).first() if dept else None
        if dept and section is None:
            row.errors.append(f"section {d['section']} does not exist for {dept.code} Y{year} S{semester}")
        if Student.query.filter_by(roll_number=d["roll_number"].upper()).first():
            row.errors.append("roll number already exists")
        if d.get("email") and User.query.filter_by(email=d["email"]).first():
            row.errors.append("email already registered")
    return rows


def encode_preview(rows: list[RowResult]) -> str:
    payload = [asdict(r) for r in rows if not r.errors]
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def decode_preview(token: str) -> list[dict]:
    try:
        return json.loads(base64.urlsafe_b64decode(token.encode()).decode())
    except Exception:
        raise ValueError("The import preview expired or was altered. Upload the file again.")


def commit_rows(payload: list[dict], actor_id: int):
    """Create users and student profiles. Returns list of (roll, username, temp_password)."""
    from .user_service import create_student
    created = []
    try:
        return _create_all(payload, actor_id, created, create_student)
    except Exception:
        db.session.rollback()
        raise


def _create_all(payload, actor_id, created, create_student):
    for item in payload:
        d = item["data"]
        dept = Department.query.filter_by(code=d["department_code"].upper()).first()
        section = Section.query.filter_by(department_id=dept.id, year=int(float(d["year"])),
                                          semester=int(float(d["semester"])),
                                          name=d["section"].upper()).first()
        profile, temp = create_student(
            roll_number=d["roll_number"], full_name=d["full_name"], section=section,
            email=d.get("email") or None, mobile=d.get("mobile") or None,
            parent_contact=d.get("parent_contact") or None,
            student_code=d.get("student_code") or None, actor_id=actor_id,
            commit=False)
        created.append((profile.roll_number, profile.user.username, temp))
    db.session.commit()  # all rows succeed together or none are saved
    return created
