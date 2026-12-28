import math
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (AttendanceCorrection, AttendanceRecord, AttendanceSession, Holiday, ODRequest,
                        PermissionRequest, Student, User)
from app.services import attendance_service as att
from app.services import od_service
from app.services import permission_service as perm
from app.services.settings_service import set_setting
from tests.conftest import monday_weeks_ago


def _session(ids, days_ago=1, faculty=None):
    # days_ago is used as a number of weeks, always landing on the period's Monday
    return att.get_or_create_session(ids.period, monday_weeks_ago(days_ago), (faculty or ids.fac).id)


def _mark_all(session_row, status):
    updates = {str(r.student_id): {"status": status} for r in session_row.records}
    att.save_draft(session_row, updates, session_row.period.faculty_id)


# ---------------------------------------------------------------- sessions and duplicates

def test_session_creation_creates_unmarked_record_per_student(ids):
    s = _session(ids)
    assert s.status == "draft"
    assert len(s.records) == len(ids.students)
    assert all(r.status == "unmarked" for r in s.records)


def test_duplicate_session_prevented_by_service(ids):
    first = _session(ids)
    second = _session(ids)
    assert first.id == second.id
    assert AttendanceSession.query.filter_by(period_id=ids.period.id).count() == 1


def test_duplicate_session_prevented_by_database(ids):
    _session(ids)
    db.session.add(AttendanceSession(period_id=ids.period.id, date=monday_weeks_ago(1)))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_duplicate_record_prevented_by_database(ids):
    s = _session(ids)
    db.session.add(AttendanceRecord(session_id=s.id, student_id=ids.students[0].id, status="present"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


# ---------------------------------------------------------------- draft / submit rules

def test_draft_save_persists_and_remarks_stored(ids):
    s = _session(ids)
    sid = ids.students[0].id
    att.save_draft(s, {str(sid): {"status": "present", "remarks": "front row"}}, ids.fac.id)
    rec = AttendanceRecord.query.filter_by(session_id=s.id, student_id=sid).one()
    assert rec.status == "present" and rec.remarks == "front row"


def test_submit_blocked_while_students_unmarked(ids):
    s = _session(ids)
    with pytest.raises(att.AttendanceError, match="unmarked"):
        att.submit(s, ids.fac.id)


def test_submit_then_locked(ids):
    s = _session(ids)
    _mark_all(s, "present")
    att.submit(s, ids.fac.id)
    assert s.status == "submitted" and s.submitted_at is not None
    with pytest.raises(att.AttendanceError):
        att.save_draft(s, {str(ids.students[0].id): {"status": "absent"}}, ids.fac.id)


def test_other_faculty_cannot_edit(ids):
    s = _session(ids)
    with pytest.raises(att.AttendanceError, match="assigned"):
        att.save_draft(s, {str(ids.students[0].id): {"status": "present"}}, ids.fac2.id)


def test_unknown_status_rejected(ids):
    s = _session(ids)
    with pytest.raises(att.AttendanceError, match="Invalid status"):
        att.save_draft(s, {str(ids.students[0].id): {"status": "sleeping"}}, ids.fac.id)


# ---------------------------------------------------------------- corrections

def test_correction_requires_reason_and_keeps_history(ids):
    s = _session(ids, days_ago=0)  # this week's Monday: inside the correction window
    _mark_all(s, "present")
    att.submit(s, ids.fac.id)
    rec = s.records[0]
    with pytest.raises(att.AttendanceError, match="reason"):
        att.correct_record(rec, "absent", "x", ids.fac.user.id, ids.fac.id)
    att.correct_record(rec, "absent", "Marked wrong student", ids.fac.user.id, ids.fac.id)
    assert rec.status == "absent"
    hist = AttendanceCorrection.query.filter_by(record_id=rec.id).all()
    assert len(hist) == 1 and hist[0].old_status == "present" and hist[0].new_status == "absent"


def test_correction_window_enforced(ids):
    s = _session(ids, days_ago=30)
    _mark_all(s, "present")
    att.submit(s, ids.fac.id)
    with pytest.raises(att.AttendanceError, match="window"):
        att.correct_record(s.records[0], "absent", "Too old to change", ids.fac.user.id, ids.fac.id)


def test_correction_of_draft_is_rejected(ids):
    s = _session(ids)
    with pytest.raises(att.AttendanceError, match="Only submitted"):
        att.correct_record(s.records[0], "absent", "Still a draft", ids.fac.user.id, ids.fac.id)


# ---------------------------------------------------------------- late arrivals

def test_late_suggestion_after_grace():
    assert att.suggest_status(time(9, 0), time(9, 15), 10) == "late"


def test_within_grace_is_present():
    assert att.suggest_status(time(9, 0), time(9, 5), 10) == "present"


def test_no_arrival_time_is_present():
    assert att.suggest_status(time(9, 0), None, 10) == "present"


# ---------------------------------------------------------------- calculation engine

def _submit_with(ids, days_ago, statuses_by_index):
    s = _session(ids, days_ago=days_ago)
    updates = {}
    for i, st in enumerate(ids.students):
        updates[str(st.id)] = {"status": statuses_by_index(i)}
    att.save_draft(s, updates, ids.fac.id)
    att.submit(s, ids.fac.id)
    return s


def test_percentage_counts_present_late_and_absent(ids):
    _submit_with(ids, 1, lambda i: ["present", "late", "absent"][i])
    s0 = att.attendance_summary(ids.students[0].id)
    s2 = att.attendance_summary(ids.students[2].id)
    assert s0["percentage"] == 100.0        # present
    assert s2["percentage"] == 0.0          # absent
    s1 = att.attendance_summary(ids.students[1].id)
    assert s1["percentage"] == 100.0        # late credited by default policy


def test_unsubmitted_and_cancelled_sessions_are_not_absences(ids):
    _submit_with(ids, 2, lambda i: "present")
    draft = _session(ids, days_ago=3)          # never submitted
    _mark_all(draft, "absent")
    cancelled = _session(ids, days_ago=4)
    cancelled.status = "cancelled"
    db.session.commit()
    summary = att.attendance_summary(ids.students[0].id)
    assert summary["eligible"] == 1
    assert summary["percentage"] == 100.0


def test_percentage_is_none_with_no_classes(ids):
    assert att.attendance_summary(ids.students[0].id)["percentage"] is None


def test_classes_needed_to_reach_target(ids):
    # 4 eligible classes, 2 credited (50%). Need n with (2+n)/(4+n) >= 0.75 -> n = 4
    sessions = []
    for days_ago, st in [(1, "present"), (2, "present"), (3, "absent"), (4, "absent")]:
        sessions.append(_submit_with(ids, days_ago, lambda i, s=st: s))
    needed = att.classes_needed_to_reach(ids.students[0].id, 75)
    expected = math.ceil((75 * 4 - 100 * 2) / 25)
    assert needed == expected == 4


def test_approved_od_converts_absence_into_credit(ids):
    s = _submit_with(ids, 1, lambda i: "absent")
    assert att.attendance_summary(ids.students[0].id)["percentage"] == 0.0
    day = s.date
    od = ODRequest(student_id=ids.students[0].id, category="Hackathon", event_name="Hack",
                   start_at=datetime.combine(day, time(8, 0)), end_at=datetime.combine(day, time(12, 0)),
                   status="approved")
    db.session.add(od)
    db.session.commit()
    assert att.attendance_summary(ids.students[0].id)["percentage"] == 100.0


def test_configurable_late_credit_policy(ids):
    set_setting("late_credit", "0")
    db.session.commit()
    _submit_with(ids, 1, lambda i: "late")
    assert att.attendance_summary(ids.students[0].id)["percentage"] == 0.0
    set_setting("late_credit", "1")
    db.session.commit()


# ---------------------------------------------------------------- OD and permissions

def test_od_requires_end_after_start(ids):
    student = ids.students[0]
    start = datetime(2026, 12, 28, 10, 0)
    with pytest.raises(od_service.ODError):
        od_service.create_request(student, {"category": "Sports", "event_name": "Relay",
                                            "location": None, "reason": None, "start_at": start,
                                            "end_at": start, "faculty_coordinator": None,
                                            "document_filename": None})


def test_od_overlap_prevented_and_never_auto_approved(ids):
    student = ids.students[0]
    start = datetime(2026, 12, 28, 10, 0)
    data = {"category": "Workshop", "event_name": "ML workshop", "location": "Lab", "reason": "r",
            "start_at": start, "end_at": start + timedelta(hours=3), "faculty_coordinator": None,
            "document_filename": None}
    od = od_service.create_request(student, data)
    assert od.status == "pending"
    with pytest.raises(od_service.ODError, match="already have an OD"):
        od_service.create_request(student, data)


def test_od_decision_is_final(ids):
    student = ids.students[0]
    start = datetime(2026, 12, 29, 10, 0)
    od = od_service.create_request(student, {"category": "Seminar", "event_name": "Talk", "location": None,
                                             "reason": None, "start_at": start,
                                             "end_at": start + timedelta(hours=1),
                                             "faculty_coordinator": None, "document_filename": None})
    hod = User.query.filter_by(role="admin").one()
    od_service.decide(od, "approved", hod)
    assert od.status == "approved"
    with pytest.raises(od_service.ODError, match="already been decided"):
        od_service.decide(od, "rejected", hod)


def test_permission_departure_and_return_keeps_present_status(ids):
    s = _session(ids)
    _mark_all(s, "present")
    student = ids.students[0]
    rec = AttendanceRecord.query.filter_by(session_id=s.id, student_id=student.id).one()
    req = PermissionRequest(student_id=student.id, period_id=ids.period.id, date=s.date,
                            permission_type="Washroom", status="approved")
    db.session.add(req)
    db.session.commit()
    t0 = datetime.combine(s.date, time(9, 20))
    perm.record_departure(req, t0, ids.fac.id)
    perm.record_return(req, t0 + timedelta(minutes=7))
    assert req.minutes_outside == 7
    assert rec.status == "present"  # temporary permission never converts present to absent


def test_return_before_departure_rejected(ids):
    req = PermissionRequest(student_id=ids.students[0].id, period_id=ids.period.id,
                            date=date.today(), permission_type="Library", status="approved")
    db.session.add(req)
    db.session.commit()
    t = datetime(2026, 12, 28, 9, 30)
    perm.record_departure(req, t, ids.fac.id)
    with pytest.raises(perm.PermissionError_):
        perm.record_return(req, t - timedelta(minutes=5))


def test_pending_permission_cannot_record_departure(ids):
    req = PermissionRequest(student_id=ids.students[0].id, period_id=ids.period.id,
                            date=date.today(), permission_type="Other", status="pending")
    db.session.add(req)
    db.session.commit()
    with pytest.raises(perm.PermissionError_):
        perm.record_departure(req, datetime.now(), ids.fac.id)


# ---------------------------------------------------------------- reports

def test_report_generation_all_formats(ids):
    _submit_with(ids, 1, lambda i: "present")
    from app.services import report_service
    admin = User.query.filter_by(role="admin").one()
    rows = report_service.build_rows(admin, {})
    assert len(rows) == 3
    csv_buf = report_service.to_csv(rows, "Test report")
    assert csv_buf.getvalue().startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    assert b"Roll number" in csv_buf.getvalue()
    assert report_service.to_xlsx(rows, "Test").getvalue()[:2] == b"PK"  # xlsx is a zip
    assert report_service.to_pdf(rows, "Test").getvalue()[:4] == b"%PDF"


def test_report_scope_limits_faculty_to_own_periods(ids):
    _submit_with(ids, 1, lambda i: "present")
    from app.services import report_service
    rows_other = report_service.build_rows(ids.fac2.user, {})
    assert rows_other == []
    rows_own = report_service.build_rows(ids.fac.user, {})
    assert len(rows_own) == 3


def test_report_rejected_for_student_role(ids):
    from app.services import report_service
    with pytest.raises(PermissionError):
        report_service.build_rows(ids.students[0].user, {})


def test_report_filters_by_status(ids):
    _submit_with(ids, 1, lambda i: ["present", "absent", "absent"][i])
    from app.services import report_service
    admin = User.query.filter_by(role="admin").one()
    rows = report_service.build_rows(admin, {"status": "absent"})
    assert len(rows) == 2


# ---------------------------------------------------------------- manual attendance works without AI

def test_manual_attendance_independent_of_ai_packages(ids, monkeypatch):
    """The core attendance path must not import or need OpenCV / face-recognition libraries."""
    import builtins
    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name.split(".")[0] in ("cv2", "face_recognition", "numpy"):
            raise ImportError(f"simulated missing AI dependency: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    s = _session(ids)
    _mark_all(s, "present")
    att.submit(s, ids.fac.id)
    assert s.status == "submitted"


def test_correction_notifies_student(ids):
    from app.models import Notification
    s = _session(ids, days_ago=0)
    _mark_all(s, "present")
    att.submit(s, ids.fac.id)
    student = ids.students[0]
    att.correct_record(s.records[0], "absent", "Wrong entry fixed", ids.fac.user.id, ids.fac.id)
    note = Notification.query.filter_by(user_id=student.user_id).one()
    assert "corrected to absent" in note.message
