"""Temporary classroom exits. Recording a permission never changes present -> absent."""
from datetime import datetime

from ..extensions import db
from ..models import AttendanceRecord, AttendanceSession, PermissionRequest, Student


class PermissionError_(Exception):
    pass


def record_departure(req: PermissionRequest, when: datetime, actor_faculty_id: int):
    if req.status != "approved":
        raise PermissionError_("Only approved permissions can record a departure.")
    if req.departure_time:
        raise PermissionError_("Departure is already recorded.")
    req.departure_time = when
    db.session.commit()


def record_return(req: PermissionRequest, when: datetime):
    if not req.departure_time:
        raise PermissionError_("Record the departure before the return.")
    if req.return_time:
        raise PermissionError_("Return is already recorded.")
    if when < req.departure_time:
        raise PermissionError_("Return time cannot be earlier than departure.")
    req.return_time = when
    db.session.commit()


def overdue(now: datetime):
    return (PermissionRequest.query.filter(
        PermissionRequest.status == "approved",
        PermissionRequest.departure_time.isnot(None),
        PermissionRequest.return_time.is_(None),
        PermissionRequest.expected_return < now).all())
