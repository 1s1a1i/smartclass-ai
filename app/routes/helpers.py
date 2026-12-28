from datetime import date, datetime, time

from flask import abort
from flask_login import current_user

from ..models import Faculty, Student


def current_faculty() -> Faculty:
    profile = current_user.faculty_profile
    if profile is None:
        abort(403)
    return profile


def current_student() -> Student:
    profile = current_user.student_profile
    if profile is None:
        abort(403)
    return profile


def parse_date(value: str | None, default: date | None = None) -> date | None:
    if not value:
        return default
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Dates must use the YYYY-MM-DD format.")


def parse_time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise ValueError("Times must use the HH:MM format.")


def parse_datetime_local(value: str | None) -> datetime | None:
    """Accept the value produced by <input type=datetime-local> (YYYY-MM-DDTHH:MM)."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("Enter a valid date and time.")
