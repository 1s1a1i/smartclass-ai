"""Attendance session lifecycle, status suggestions and the centralized calculation engine."""
from ..timeutil import utcnow
import math
from datetime import date, datetime, time, timedelta

from ..extensions import db
from ..models import (AttendanceCorrection, AttendanceRecord, AttendanceSession,
                      ATTENDANCE_STATUSES, AuditLog, ODRequest, Period, Student)
from .settings_service import get_float, get_int, get_setting


class AttendanceError(Exception):
    """Raised for rule violations; the message is safe to show to the user."""


def suggest_status(period_start: time, arrival: time | None, grace_minutes: int) -> str:
    """Suggest 'late' when arrival exceeds start + grace, otherwise 'present'."""
    if arrival is None:
        return "present"
    start_dt = datetime.combine(date.today(), period_start)
    arrival_dt = datetime.combine(date.today(), arrival)
    return "late" if arrival_dt - start_dt > timedelta(minutes=grace_minutes) else "present"


def get_or_create_session(period: Period, day: date, actor_faculty_id: int) -> AttendanceSession:
    """Return the single session for (period, date), creating it with one unmarked record per student.

    Creation is idempotent: a concurrent or repeated request returns the existing session.
    """
    session_row = AttendanceSession.query.filter_by(period_id=period.id, date=day).first()
    if session_row:
        return session_row
    if day.weekday() != period.day_of_week:
        raise AttendanceError("This class is not scheduled on that day of the week.")
    session_row = AttendanceSession(period_id=period.id, date=day, status="draft")
    db.session.add(session_row)
    try:
        db.session.flush()
    except Exception:  # unique constraint race: someone else created it first
        db.session.rollback()
        return AttendanceSession.query.filter_by(period_id=period.id, date=day).one()
    students = (Student.query.filter_by(section_id=period.section_id, enrollment_active=True)
                .order_by(Student.roll_number).all())
    for s in students:
        db.session.add(AttendanceRecord(session_id=session_row.id, student_id=s.id, status="unmarked"))
    db.session.commit()
    return session_row


def assert_faculty_owns(period: Period, faculty_id: int):
    if period.faculty_id != faculty_id:
        raise AttendanceError("Only the faculty assigned to this period can change its attendance.")


def save_draft(session_row: AttendanceSession, updates: dict, actor_faculty_id: int):
    """updates: {student_id: {"status": str, "arrival_time": time|None, "remarks": str|None}}"""
    if session_row.status == "submitted":
        raise AttendanceError("Submitted attendance cannot be changed here. Use a correction with a reason.")
    if session_row.status == "cancelled":
        raise AttendanceError("This class is cancelled.")
    assert_faculty_owns(session_row.period, actor_faculty_id)
    records = {r.student_id: r for r in session_row.records}
    for student_id, data in updates.items():
        record = records.get(int(student_id))
        if record is None:
            raise AttendanceError("Student is not enrolled in this section.")
        status = data.get("status", record.status)
        if status not in ATTENDANCE_STATUSES:
            raise AttendanceError(f"Invalid status: {status}")
        if status != record.status:
            # A person changed this status: record it as manual so recognition never overrides it.
            record.status = status
            record.marked_by = "manual"
            record.confidence = None
        if "arrival_time" in data:
            record.arrival_time = data["arrival_time"]
        if "remarks" in data:
            record.remarks = (data["remarks"] or "")[:255] or None
    db.session.commit()


def submit(session_row: AttendanceSession, actor_faculty_id: int):
    if session_row.status == "submitted":
        raise AttendanceError("Attendance is already submitted.")
    assert_faculty_owns(session_row.period, actor_faculty_id)
    unmarked = [r for r in session_row.records if r.status == "unmarked"]
    if unmarked:
        # Never count unmarked attendance as absent automatically.
        raise AttendanceError(f"{len(unmarked)} student(s) are still unmarked. Mark every student before submitting.")
    session_row.status = "submitted"
    session_row.submitted_at = utcnow()
    session_row.submitted_by_id = actor_faculty_id
    db.session.commit()


def correct_record(record: AttendanceRecord, new_status: str, reason: str, actor_user_id: int,
                   actor_faculty_id: int | None):
    """Change a submitted record. Requires a reason and writes an append-only history row."""
    if not reason or len(reason.strip()) < 5:
        raise AttendanceError("A correction needs a reason of at least 5 characters.")
    if new_status not in ATTENDANCE_STATUSES or new_status == "unmarked":
        raise AttendanceError("Choose a valid attendance status.")
    session_row = record.session
    if session_row.status != "submitted":
        raise AttendanceError("Only submitted attendance can be corrected.")
    window = get_int("correction_window_days")
    if (date.today() - session_row.date).days > window:
        raise AttendanceError(f"The correction window of {window} days has closed for this session.")
    if actor_faculty_id is not None:
        assert_faculty_owns(session_row.period, actor_faculty_id)
    if record.status == new_status:
        raise AttendanceError("The status is already set to that value.")
    db.session.add(AttendanceCorrection(
        record_id=record.id, old_status=record.status, new_status=new_status,
        reason=reason.strip()[:255], changed_by_id=actor_user_id))
    db.session.add(AuditLog(actor_id=actor_user_id, action="attendance.correct",
                            detail=f"record={record.id} {record.status}->{new_status}"))
    record.status = new_status
    from .notification_service import notify
    notify(record.student.user_id,
           f"Attendance for {session_row.period.subject.code} on {session_row.date:%d %b} was corrected to {new_status}.",
           "/student/history")
    db.session.commit()


# ---------------------------------------------------------------- calculation engine

def _od_covers(student_id: int, day: date, period: Period, approved_ods) -> bool:
    start = datetime.combine(day, period.start_time)
    end = datetime.combine(day, period.end_time)
    return any(od.student_id == student_id and od.start_at <= start and od.end_at >= end
               for od in approved_ods)


def _credit_for(status: str) -> float:
    if status == "present":
        return 1.0
    if status == "late":
        return get_float("late_credit")
    if status == "od":
        return get_float("od_credit")
    if status == "permission":
        return get_float("permission_credit")
    return 0.0  # absent


def student_records(student_id: int, date_from=None, date_to=None, subject_id=None):
    """Submitted, countable records for a student. Cancelled and draft sessions are excluded."""
    q = (db.session.query(AttendanceRecord, AttendanceSession, Period)
         .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
         .join(Period, AttendanceSession.period_id == Period.id)
         .filter(AttendanceRecord.student_id == student_id,
                 AttendanceSession.status == "submitted",
                 AttendanceRecord.status != "unmarked"))
    if date_from:
        q = q.filter(AttendanceSession.date >= date_from)
    if date_to:
        q = q.filter(AttendanceSession.date <= date_to)
    if subject_id:
        q = q.filter(Period.subject_id == subject_id)
    return q.order_by(AttendanceSession.date, Period.start_time).all()


def attendance_summary(student_id: int, date_from=None, date_to=None, subject_id=None):
    """Return dict with totals and percentage. Percentage is None when nothing is conducted yet."""
    od_rows = ODRequest.query.filter_by(student_id=student_id, status="approved").all()
    counts = {s: 0 for s in ATTENDANCE_STATUSES}
    credited = 0.0
    eligible = 0
    for record, session_row, period in student_records(student_id, date_from, date_to, subject_id):
        status = record.status
        if status == "absent" and _od_covers(student_id, session_row.date, period, od_rows):
            status = "od"  # approved OD converts an absence into an OD period
        counts[status] = counts.get(status, 0) + 1
        credited += _credit_for(status)
        eligible += 1
    percentage = round(100.0 * credited / eligible, 2) if eligible else None
    return {"eligible": eligible, "credited": round(credited, 2), "percentage": percentage,
            "counts": counts}


def classes_needed_to_reach(student_id: int, target: float | None = None, subject_id=None):
    """Consecutive future classes that must all be attended to reach the target percentage."""
    target = target if target is not None else get_float("min_attendance")
    summary = attendance_summary(student_id, subject_id=subject_id)
    credited, eligible = summary["credited"], summary["eligible"]
    if eligible == 0:
        return 0
    if summary["percentage"] >= target:
        return 0
    if target >= 100:
        return None  # impossible to reach 100% once any class was missed
    needed = math.ceil((target * eligible - 100.0 * credited) / (100.0 - target))
    return max(needed, 0)


def subject_breakdown(student_id: int):
    from ..models import Subject
    rows = []
    subject_ids = {p.subject_id for _, _, p in student_records(student_id)}
    for sid in sorted(subject_ids):
        subject = Subject.query.get(sid)
        rows.append({"subject": subject, **attendance_summary(student_id, subject_id=sid)})
    return rows
