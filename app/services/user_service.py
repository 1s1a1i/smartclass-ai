import re
import secrets

from ..extensions import db
from ..models import AuditLog, Department, Faculty, Section, Student, User

USERNAME_RE = re.compile(r"^[a-z0-9_.]{3,40}$")


class UserError(Exception):
    pass


def generate_temp_password() -> str:
    # 12 url-safe characters, shown to the administrator once and never stored in plain text.
    return secrets.token_urlsafe(9)


def create_user(*, username, full_name, role, department_id=None, email=None, password=None,
                actor_id=None) -> tuple[User, str]:
    username = (username or "").strip().lower()
    if not USERNAME_RE.match(username):
        raise UserError(f"Invalid username '{username}'. Use 3-40 lowercase letters, digits, '.' or '_'.")
    if User.query.filter_by(username=username).first():
        raise UserError(f"Username '{username}' already exists.")
    if email and User.query.filter_by(email=email).first():
        raise UserError(f"Email '{email}' is already registered.")
    if role not in ("admin", "hod", "faculty", "coordinator", "student"):
        raise UserError("Invalid role.")
    if role in ("hod", "faculty", "coordinator", "student") and not department_id:
        raise UserError("A department is required for this role.")
    temp = password or generate_temp_password()
    user = User(username=username, full_name=full_name.strip(), role=role,
                email=(email or None), department_id=department_id,
                must_change_password=True)
    user.set_password(temp)
    db.session.add(user)
    db.session.flush()
    db.session.add(AuditLog(actor_id=actor_id, action="user.create", detail=f"{username} ({role})"))
    return user, temp


def create_faculty(*, username, full_name, employee_id, department_id, designation, mobile,
                   email, role="faculty", actor_id=None):
    if Faculty.query.filter_by(employee_id=employee_id).first():
        raise UserError(f"Employee ID '{employee_id}' already exists.")
    user, temp = create_user(username=username, full_name=full_name, role=role,
                             department_id=department_id, email=email, actor_id=actor_id)
    profile = Faculty(user_id=user.id, employee_id=employee_id, designation=designation or None,
                      mobile=mobile or None, department_id=department_id)
    db.session.add(profile)
    db.session.commit()
    return profile, temp


def create_student(*, roll_number, full_name, section: Section, email=None, mobile=None,
                   parent_contact=None, student_code=None, actor_id=None, commit=True):
    roll_number = roll_number.strip().upper()
    if Student.query.filter_by(roll_number=roll_number).first():
        raise UserError(f"Roll number {roll_number} already exists.")
    code = (student_code or roll_number).strip().upper()
    if Student.query.filter_by(student_code=code).first():
        raise UserError(f"Student ID {code} already exists.")
    user, temp = create_user(username=roll_number.lower(), full_name=full_name, role="student",
                             department_id=section.department_id, email=email, actor_id=actor_id)
    profile = Student(user_id=user.id, student_code=code, roll_number=roll_number,
                      section_id=section.id, mobile=mobile or None,
                      parent_contact=parent_contact or None)
    db.session.add(profile)
    db.session.flush()  # link profile.user immediately, even when the caller commits later
    if commit:
        db.session.commit()
    return profile, temp
