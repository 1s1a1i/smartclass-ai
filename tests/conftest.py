import os
import sys
from datetime import date, time, timedelta

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
from app.config import TestConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (Classroom, Department, Faculty, Period, Section, Student, Subject,  # noqa: E402
                        User)
from app.security import login_limiter  # noqa: E402
from app.services.user_service import create_faculty, create_student  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    class Cfg(TestConfig):
        UPLOAD_FOLDER = str(tmp_path / "uploads")
    application = create_app(Cfg)
    with application.app_context():
        db.create_all()
        login_limiter._attempts.clear()
        seed_minimal()
        yield application
        db.session.remove()
        db.drop_all()


def seed_minimal():
    dept = Department(code="CSE", name="Computer Science")
    db.session.add(dept)
    db.session.flush()
    admin = User(username="admin", full_name="Admin", role="admin", email="a@x.test")
    admin.set_password("Admin@12345")
    db.session.add(admin)
    section = Section(department_id=dept.id, year=2, semester=3, name="A")
    db.session.add(section)
    db.session.flush()
    subject = Subject(code="CS301", name="DBMS", department_id=dept.id)
    subject2 = Subject(code="CS302", name="OS", department_id=dept.id)
    room = Classroom(name="LH-1", capacity=60)
    room2 = Classroom(name="LH-2", capacity=60)
    db.session.add_all([subject, subject2, room, room2])
    db.session.commit()
    fac, _ = create_faculty(username="fac1", full_name="Dr Fac One", employee_id="E1",
                            department_id=dept.id, designation="Prof", mobile="1", email="f1@x.test")
    fac2, _ = create_faculty(username="fac2", full_name="Dr Fac Two", employee_id="E2",
                             department_id=dept.id, designation="Prof", mobile="2", email="f2@x.test")
    fac.user.set_password("Faculty@123")
    fac.user.must_change_password = False
    fac2.user.set_password("Faculty@123")
    fac2.user.must_change_password = False
    db.session.commit()
    for roll, name in [("CSE01", "Asha"), ("CSE02", "Bilal"), ("CSE03", "Chitra")]:
        st, _ = create_student(roll_number=roll, full_name=name, section=section)
        st.user.set_password("Student@123")
        st.user.must_change_password = False
    db.session.commit()
    # Period: Monday 09:00-10:00 taught by fac to section A in LH-1
    period = Period(day_of_week=0, period_number=1, start_time=time(9, 0), end_time=time(10, 0),
                    section_id=section.id, subject_id=subject.id, faculty_id=fac.id,
                    classroom_id=room.id)
    db.session.add(period)
    db.session.commit()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def ids(app):
    """Convenience handles for seeded rows (fresh query each time)."""
    class H:
        pass
    h = H()
    h.dept = Department.query.filter_by(code="CSE").one()
    h.section = Section.query.one()
    h.subject = Subject.query.filter_by(code="CS301").one()
    h.subject2 = Subject.query.filter_by(code="CS302").one()
    h.room = Classroom.query.filter_by(name="LH-1").one()
    h.room2 = Classroom.query.filter_by(name="LH-2").one()
    h.fac = Faculty.query.filter_by(employee_id="E1").one()
    h.fac2 = Faculty.query.filter_by(employee_id="E2").one()
    h.period = Period.query.one()
    h.students = Student.query.order_by(Student.roll_number).all()
    return h


def login(client, username, password):
    return client.post("/auth/login", data={"username": username, "password": password})


def monday_weeks_ago(weeks):
    """A Monday, `weeks` weeks before the most recent Monday (the seeded period is on Mondays)."""
    today = date.today()
    last_monday = today - timedelta(days=today.weekday())
    return last_monday - timedelta(weeks=weeks)
