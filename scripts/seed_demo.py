"""Seed realistic FICTIONAL demonstration data.

Creates: 1 college, 5 departments, sections across years, subjects, classrooms,
a weekly timetable, 150 students, 15 faculty, 5 HODs, historical attendance,
sample OD and permission requests, and notifications.

Usage (from the project root):  python -m scripts.seed_demo
Development credentials are documented in README.md. Do NOT run in production.
"""
import os
import random
import sys
from datetime import date, datetime, time, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (AttendanceRecord, AttendanceSession, Classroom, Department, Faculty,  # noqa: E402
                        Holiday, ODRequest, PermissionRequest, Period, Section, Student, Subject,
                        User, Notification)
from app.services import attendance_service as att  # noqa: E402
from app.services.user_service import create_faculty, create_student  # noqa: E402

random.seed(42)
DEMO_PASSWORD = "Demo@2026"  # development only; every demo account is forced to change it at first login

DEPARTMENTS = [
    ("CSE", "Computer Science & Engineering"),
    ("AIDS", "Artificial Intelligence & Data Science"),
    ("ECE", "Electronics & Communication"),
    ("MECH", "Mechanical Engineering"),
    ("CIVIL", "Civil Engineering"),
]
FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Ishaan", "Meera", "Rohan", "Sana", "Vihaan", "Tara",
         "Aditya", "Nisha", "Arjun", "Kavya", "Dev", "Riya", "Yash", "Pooja", "Harsh", "Lakshmi"]
LAST = ["Reddy", "Sharma", "Iyer", "Patel", "Khan", "Verma", "Nair", "Gupta", "Das", "Rao", "Mehta", "Joshi"]
SUBJECTS = {
    "CSE": [("CS301", "Database Management Systems"), ("CS302", "Operating Systems"), ("CS303", "Computer Networks")],
    "AIDS": [("AI301", "Machine Learning"), ("AI302", "Python for Data Science"), ("AI303", "Statistics")],
    "ECE": [("EC301", "Digital Electronics"), ("EC302", "Signals & Systems"), ("EC303", "Microprocessors")],
    "MECH": [("ME301", "Thermodynamics"), ("ME302", "Fluid Mechanics"), ("ME303", "Machine Design")],
    "CIVIL": [("CE301", "Structural Analysis"), ("CE302", "Surveying"), ("CE303", "Geotechnics")],
}
SLOTS = [(time(9, 0), time(10, 0)), (time(10, 0), time(11, 0)), (time(11, 15), time(12, 15)),
         (time(13, 0), time(14, 0))]


def reset():
    """Wipe the database and rebuild it with the real migrations (the same path production uses)."""
    from flask_migrate import upgrade
    from sqlalchemy import text
    db.drop_all()
    db.session.execute(text("DROP TABLE IF EXISTS alembic_version"))
    db.session.commit()
    upgrade()


def main():
    app = create_app()
    with app.app_context():
        reset()
        admin = User(username="admin", full_name="Dr. Lakshmi Admin", role="admin",
                     email="admin@demo.example", must_change_password=False)
        admin.set_password(DEMO_PASSWORD)
        db.session.add(admin)

        depts = {}
        for code, name in DEPARTMENTS:
            d = Department(code=code, name=name)
            db.session.add(d)
            depts[code] = d
        db.session.flush()

        # HODs (one per department)
        hods = {}
        for code, _ in DEPARTMENTS:
            hod = User(username=f"hod.{code.lower()}", full_name=f"Prof. HOD {code}", role="hod",
                       email=f"hod.{code.lower()}@demo.example", department_id=depts[code].id,
                       must_change_password=False)
            hod.set_password(DEMO_PASSWORD)
            db.session.add(hod)
            hods[code] = hod
        db.session.flush()

        # Faculty: 3 per department
        faculty_by_dept = {}
        n = 0
        for code, _ in DEPARTMENTS:
            faculty_by_dept[code] = []
            for i in range(3):
                n += 1
                prof, _ = create_faculty(
                    username=f"faculty{n:02d}", full_name=f"Dr. Faculty {code}-{i + 1}",
                    employee_id=f"EMP{n:03d}", department_id=depts[code].id,
                    designation="Assistant Professor", mobile=f"90000{n:05d}",
                    email=f"faculty{n:02d}@demo.example", role="faculty")
                prof.user.set_password(DEMO_PASSWORD)
                prof.user.must_change_password = False
                faculty_by_dept[code].append(prof)
        db.session.commit()

        # Subjects, classrooms, sections
        subject_map = {}
        for code, subs in SUBJECTS.items():
            for scode, sname in subs:
                s = Subject(code=scode, name=sname, department_id=depts[code].id)
                db.session.add(s)
                subject_map.setdefault(code, []).append(s)
        rooms = []
        for i in range(1, 21):  # 20 lecture halls: enough for every section's slot at once
            rooms.append(Classroom(name=f"LH-{100 + i}", capacity=70, is_lab=False))
        for i in range(1, 5):
            rooms.append(Classroom(name=f"LAB-{i}", capacity=40, is_lab=True))
        db.session.add_all(rooms)
        db.session.flush()

        sections = []
        # Three sections per department (two in year 1, one in year 2) match the three faculty
        # per department, so every concurrent class can have its own teacher.
        layout = [(1, "A", 0), (1, "B", 1), (2, "A", 2)]
        for code, _ in DEPARTMENTS:
            for year, name, coord_idx in layout:
                coordinator = faculty_by_dept[code][coord_idx]
                coordinator.user.role = "coordinator"
                sec = Section(department_id=depts[code].id, year=year, semester=year * 2 - 1,
                              name=name, coordinator_id=coordinator.id)
                db.session.add(sec)
                sections.append(sec)
        db.session.commit()

        # Weekly timetable. Every slot goes through the same conflict checker the app uses,
        # so the demo timetable never double-books a faculty member, section or room.
        from app.services.timetable_service import find_conflicts
        for sec in sections:
            code = sec.department.code
            subs = subject_map[code]
            for day in range(5):
                for idx, (start, end) in enumerate(SLOTS):
                    if day == 4 and idx == 2:
                        continue  # keep a free slot on Friday afternoon
                    subj = subs[(idx + day) % len(subs)]
                    placed = False
                    for k in range(len(faculty_by_dept[code])):
                        fac = faculty_by_dept[code][(idx + day + sec.id + k) % len(faculty_by_dept[code])]
                        for room in rooms:
                            if find_conflicts(day, start, end, sec.id, fac.id, room.id):
                                continue
                            db.session.add(Period(day_of_week=day, period_number=idx + 1, start_time=start,
                                                  end_time=end, section_id=sec.id, subject_id=subj.id,
                                                  faculty_id=fac.id, classroom_id=room.id))
                            db.session.flush()
                            placed = True
                            break
                        if placed:
                            break
                    if not placed:
                        raise RuntimeError(f"Could not place {sec.label} day {day} period {idx + 1}")
        db.session.commit()

        # 150 students spread across sections
        roll = 1
        students = []
        for sec in sections:
            count = 150 // len(sections) + (1 if sec.id <= 150 % len(sections) else 0)
            for _ in range(count):
                if roll > 150:
                    break
                name = f"{random.choice(FIRST)} {random.choice(LAST)}"
                rnum = f"{sec.department.code}{sec.year}{roll:03d}"
                prof, _ = create_student(roll_number=rnum, full_name=name, section=sec,
                                         email=f"{rnum.lower()}@demo.example",
                                         mobile=f"98000{roll:05d}", parent_contact=f"97000{roll:05d}",
                                         commit=False)
                prof.user.set_password(DEMO_PASSWORD)
                prof.user.must_change_password = False
                students.append(prof)
                roll += 1
        db.session.commit()

        # Holiday and historical attendance for the last 3 weeks
        today = date.today()
        db.session.add(Holiday(date=today - timedelta(days=10), name="Demo holiday"))
        db.session.commit()

        periods = Period.query.all()
        statuses = ["present"] * 8 + ["late", "absent", "absent", "od"]
        for offset in range(21, 0, -1):
            day = today - timedelta(days=offset)
            if day.weekday() >= 5 or Holiday.query.filter_by(date=day).first():
                continue
            for p in Period.query.filter_by(day_of_week=day.weekday()).all():
                sess = AttendanceSession(period_id=p.id, date=day, status="submitted",
                                         submitted_by_id=p.faculty_id, submitted_at=datetime.now())
                db.session.add(sess)
                db.session.flush()
                for stu in Student.query.filter_by(section_id=p.section_id).all():
                    st = random.choice(statuses)
                    arrival = time(p.start_time.hour, p.start_time.minute + (15 if st == "late" else 0)) \
                        if st in ("late", "present") and p.start_time.minute + 15 < 60 else None
                    db.session.add(AttendanceRecord(session_id=sess.id, student_id=stu.id, status=st,
                                                    arrival_time=arrival))
        db.session.commit()

        # Sample OD and permission requests, plus notifications
        some = random.sample(students, 12)
        for i, stu in enumerate(some[:8]):
            start = datetime.combine(today - timedelta(days=5 + i), time(9, 0))
            db.session.add(ODRequest(student_id=stu.id, category=["Hackathon", "Workshop", "Sports"][i % 3],
                                     event_name=f"Demo event {i + 1}", location="Main auditorium",
                                     reason="Participation in an approved activity",
                                     start_at=start, end_at=start + timedelta(hours=6),
                                     status=["pending", "approved", "rejected"][i % 3],
                                     faculty_coordinator="Dr. Faculty"))
        for stu in some[8:]:
            p = Period.query.filter_by(section_id=stu.section_id).first()
            db.session.add(PermissionRequest(student_id=stu.id, period_id=p.id, date=today,
                                             permission_type="Washroom", reason="Demo request",
                                             status="pending"))
        db.session.add(Notification(user_id=hods["CSE"].id, message="Demo: 2 OD requests pending approval",
                                    link="/hod/od"))
        db.session.commit()
        print("Demo data created.")
        print(f"Admin:   admin / {DEMO_PASSWORD}")
        print(f"HODs:    hod.cse, hod.aids, hod.ece, hod.mech, hod.civil / {DEMO_PASSWORD}")
        print(f"Faculty: faculty01 … faculty15 / {DEMO_PASSWORD}")
        print(f"Students: roll numbers like CSE1001 (username = roll in lowercase) / {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
