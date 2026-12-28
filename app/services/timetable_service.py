"""Timetable rules: conflict detection and current-class detection."""
from datetime import date, datetime, time, timedelta

from ..models import Period


def _overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


def find_conflicts(day_of_week, start, end, section_id, faculty_id, classroom_id,
                   exclude_period_id=None):
    """Return a list of human-readable conflict messages (empty when the slot is free)."""
    problems = []
    if start >= end:
        return ["Start time must be earlier than end time."]

    candidates = Period.query.filter(Period.day_of_week == day_of_week)
    if exclude_period_id:
        candidates = candidates.filter(Period.id != exclude_period_id)

    for p in candidates.all():
        if not _overlaps(start, end, p.start_time, p.end_time):
            continue
        if p.faculty_id == faculty_id:
            problems.append(
                f"Faculty already teaches {p.subject.code} to {p.section.label} "
                f"at {p.start_time:%H:%M}-{p.end_time:%H:%M}.")
        if p.section_id == section_id:
            problems.append(
                f"Section {p.section.label} already has {p.subject.code} "
                f"at {p.start_time:%H:%M}-{p.end_time:%H:%M}.")
        if p.classroom_id == classroom_id:
            problems.append(
                f"Classroom {p.classroom.name} is already booked "
                f"at {p.start_time:%H:%M}-{p.end_time:%H:%M}.")
    # Remove duplicate messages while keeping order
    return list(dict.fromkeys(problems))


def periods_for_faculty_on(faculty_id, day):
    return (Period.query.filter_by(faculty_id=faculty_id, day_of_week=day.weekday())
            .order_by(Period.start_time).all())


def periods_for_section_on(section_id, day):
    return (Period.query.filter_by(section_id=section_id, day_of_week=day.weekday())
            .order_by(Period.start_time).all())


def current_period(faculty_id, now=None):
    """The period the faculty is teaching right now, else the next upcoming one today."""
    now = now or datetime.now()
    today_periods = periods_for_faculty_on(faculty_id, now.date())
    for p in today_periods:
        if p.start_time <= now.time() < p.end_time:
            return p, "current"
    for p in today_periods:
        if p.start_time > now.time():
            return p, "upcoming"
    return None, None

