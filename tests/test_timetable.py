from datetime import datetime, time

from app.models import Period
from app.services.timetable_service import current_period, find_conflicts


def test_valid_slot_has_no_conflicts(ids):
    assert find_conflicts(1, time(9, 0), time(10, 0), ids.section.id, ids.fac2.id, ids.room2.id) == []


def test_faculty_double_booking_detected(ids):
    problems = find_conflicts(0, time(9, 30), time(10, 30), ids.section.id, ids.fac.id, ids.room2.id)
    assert any("Faculty already teaches" in p for p in problems)


def test_section_overlap_detected(ids):
    problems = find_conflicts(0, time(9, 0), time(10, 0), ids.section.id, ids.fac2.id, ids.room2.id)
    assert any("Section" in p for p in problems)


def test_classroom_clash_detected(ids):
    problems = find_conflicts(0, time(9, 0), time(10, 0), ids.section.id, ids.fac2.id, ids.room.id)
    assert any("Classroom" in p for p in problems)


def test_invalid_times_rejected(ids):
    problems = find_conflicts(0, time(11, 0), time(10, 0), ids.section.id, ids.fac2.id, ids.room2.id)
    assert problems == ["Start time must be earlier than end time."]


def test_back_to_back_periods_do_not_conflict(ids):
    # 10:00-11:00 starts exactly when the seeded 09:00-10:00 period ends
    assert find_conflicts(0, time(10, 0), time(11, 0), ids.section.id, ids.fac.id, ids.room.id) == []


def test_current_period_detection(ids):
    now = datetime(2026, 12, 28, 9, 30)  # a Monday
    period, mode = current_period(ids.fac.id, now)
    assert period.id == ids.period.id and mode == "current"


def test_upcoming_period_when_between_classes(ids):
    now = datetime(2026, 12, 28, 8, 0)
    period, mode = current_period(ids.fac.id, now)
    assert period.id == ids.period.id and mode == "upcoming"


def test_no_period_after_hours(ids):
    now = datetime(2026, 12, 28, 18, 0)
    assert current_period(ids.fac.id, now) == (None, None)
