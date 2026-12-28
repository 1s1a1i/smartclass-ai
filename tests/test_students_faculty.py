import io

import pytest
from openpyxl import Workbook

from app.models import Section, Student, User
from app.services import import_service
from app.services.user_service import UserError, create_faculty, create_student
from app.extensions import db


def test_student_creation_creates_linked_account(app, ids):
    profile, temp = create_student(roll_number="CSE09", full_name="Dev", section=ids.section)
    db.session.commit()
    assert profile.user.role == "student"
    assert profile.user.must_change_password is True
    assert profile.user.check_password(temp)


def test_duplicate_roll_number_rejected(app, ids):
    with pytest.raises(UserError):
        create_student(roll_number="CSE01", full_name="Copy", section=ids.section)
    db.session.rollback()


def test_faculty_creation(app, ids):
    profile, temp = create_faculty(username="newfac", full_name="New Faculty", employee_id="E9",
                                   department_id=ids.dept.id, designation="Lecturer", mobile="9",
                                   email="n@x.test")
    assert profile.user.role == "faculty"
    assert profile.user.check_password(temp)


def test_duplicate_username_rejected(app, ids):
    with pytest.raises(UserError):
        create_faculty(username="fac1", full_name="Clash", employee_id="E77",
                       department_id=ids.dept.id, designation="", mobile="", email=None)
    db.session.rollback()


def _xlsx(rows, headers=None):
    wb = Workbook()
    ws = wb.active
    ws.append(headers or import_service.TEMPLATE_HEADERS)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_template_builds(app):
    assert import_service.build_template().getbuffer().nbytes > 0


def test_excel_missing_required_column_is_rejected(app):
    data = _xlsx([], headers=["roll_number", "full_name"])
    with pytest.raises(ValueError, match="Missing required column"):
        import_service.parse_workbook(data)


def test_excel_validation_flags_bad_rows(app, ids):
    data = _xlsx([
        ["CSE20", "Valid Student", "CSE", 2, 3, "A", "", "", "", ""],
        ["CSE21", "", "CSE", 2, 3, "A", "", "", "", ""],               # missing name
        ["CSE22", "Bad Dept", "XYZ", 2, 3, "A", "", "", "", ""],       # unknown dept
        ["CSE23", "Bad Section", "CSE", 2, 3, "Q", "", "", "", ""],    # unknown section
        ["CSE01", "Existing", "CSE", 2, 3, "A", "", "", "", ""],       # duplicate roll
        ["CSE20", "Dup in file", "CSE", 2, 3, "A", "", "", "", ""],    # duplicate in same file
    ])
    rows = import_service.validate_rows(import_service.parse_workbook(data))
    valid = [r for r in rows if not r.errors]
    assert len(valid) == 1 and valid[0].data["roll_number"] == "CSE20"
    errors = " | ".join(" ".join(r.errors) for r in rows)
    assert "required" in errors and "unknown department" in errors
    assert "does not exist" in errors and "already exists" in errors and "duplicate" in errors


def test_excel_import_commit_is_all_or_nothing(app, ids):
    payload = [
        {"data": {"roll_number": "CSE30", "full_name": "Good", "department_code": "CSE", "year": "2",
                  "semester": "3", "section": "A", "email": "", "mobile": "", "parent_contact": "",
                  "student_code": ""}},
        {"data": {"roll_number": "CSE31", "full_name": "Bad", "department_code": "CSE", "year": "2",
                  "semester": "3", "section": "NOPE", "email": "", "mobile": "", "parent_contact": "",
                  "student_code": ""}},
    ]
    before = Student.query.count()
    with pytest.raises(Exception):
        import_service.commit_rows(payload, actor_id=None)
    db.session.rollback()
    assert Student.query.count() == before  # the good row was not saved either


def test_excel_import_commits_valid_rows(app, ids):
    payload = [{"data": {"roll_number": "CSE40", "full_name": "Imported", "department_code": "CSE",
                         "year": "2", "semester": "3", "section": "A", "email": "", "mobile": "",
                         "parent_contact": "", "student_code": ""}}]
    created = import_service.commit_rows(payload, actor_id=None)
    assert created[0][0] == "CSE40"
    assert Student.query.filter_by(roll_number="CSE40").one()
