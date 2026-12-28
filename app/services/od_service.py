"""On Duty requests. Approval is always a human decision; nothing is auto-approved."""
from ..timeutil import utcnow
from datetime import datetime

from ..extensions import db
from ..models import AuditLog, ODRequest, Period, Student, User
from .notification_service import notify


class ODError(Exception):
    pass


def periods_in_window(student: Student, start: datetime, end: datetime):
    """Timetable periods of the student's section that fall inside the OD window, by date."""
    matches = []
    day = start.date()
    while day <= end.date():
        for p in Period.query.filter_by(section_id=student.section_id, day_of_week=day.weekday()).all():
            p_start = datetime.combine(day, p.start_time)
            p_end = datetime.combine(day, p.end_time)
            if p_start >= start and p_end <= end:
                matches.append((day, p))
        day = day.fromordinal(day.toordinal() + 1)
    return matches


def create_request(student: Student, data: dict) -> ODRequest:
    if data["end_at"] <= data["start_at"]:
        raise ODError("End time must be after start time.")
    overlapping = ODRequest.query.filter(
        ODRequest.student_id == student.id,
        ODRequest.status != "rejected",
        ODRequest.start_at < data["end_at"],
        ODRequest.end_at > data["start_at"]).first()
    if overlapping:
        raise ODError("You already have an OD request covering part of this time window.")
    od = ODRequest(student_id=student.id, **data)
    db.session.add(od)
    db.session.flush()
    coordinator = student.section.coordinator
    if coordinator:
        notify(coordinator.user_id, f"New OD request from {student.name}: {od.event_name}", "/coordinator/")
    hods = User.query.filter_by(role="hod", department_id=student.section.department_id).all()
    for hod in hods:
        notify(hod.id, f"New OD request from {student.name}: {od.event_name}", "/hod/od")
    db.session.commit()
    return od


def decide(od: ODRequest, decision: str, actor: User, remarks: str | None = None):
    if od.status != "pending":
        raise ODError("This request has already been decided.")
    if decision not in ("approved", "rejected"):
        raise ODError("Invalid decision.")
    od.status = decision
    od.decided_by_id = actor.id
    od.decision_remarks = (remarks or "")[:255] or None
    od.decided_at = utcnow()
    db.session.add(AuditLog(actor_id=actor.id, action=f"od.{decision}", detail=f"od={od.id}"))
    notify(od.student.user_id, f"Your OD request '{od.event_name}' was {decision}.", "/student/od")
    db.session.commit()
