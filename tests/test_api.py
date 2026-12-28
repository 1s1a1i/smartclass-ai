from datetime import date, timedelta

from app.extensions import db
from app.models import AttendanceSession
from app.services import attendance_service as att
from tests.conftest import login, monday_weeks_ago


def _draft_session(ids):
    return att.get_or_create_session(ids.period, monday_weeks_ago(1), ids.fac.id)


def test_autosave_draft_returns_server_confirmation(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    sid = ids.students[0].id
    r = client.post(f"/api/attendance/{s.id}/draft",
                    json={"updates": {str(sid): {"status": "present", "arrival_time": None,
                                                 "remarks": "ok"}}})
    body = r.get_json()
    assert r.status_code == 200 and body["ok"] is True and body["saved_at"]
    assert body["status"] == "draft"


def test_autosave_rejects_invalid_status(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    r = client.post(f"/api/attendance/{s.id}/draft",
                    json={"updates": {str(ids.students[0].id): {"status": "bogus"}}})
    assert r.status_code == 409 and r.get_json()["ok"] is False


def test_autosave_rejects_bad_time_format(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    r = client.post(f"/api/attendance/{s.id}/draft",
                    json={"updates": {str(ids.students[0].id): {"arrival_time": "9am"}}})
    assert r.status_code == 400


def test_autosave_refuses_submitted_session(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    att.save_draft(s, {str(r.student_id): {"status": "present"} for r in s.records}, ids.fac.id)
    att.submit(s, ids.fac.id)
    r = client.post(f"/api/attendance/{s.id}/draft",
                    json={"updates": {str(ids.students[0].id): {"status": "absent"}}})
    assert r.status_code == 409


def test_autosave_forbidden_for_students(client, ids):
    login(client, "cse01", "Student@123")
    s = _draft_session(ids)
    r = client.post(f"/api/attendance/{s.id}/draft", json={"updates": {}})
    assert r.status_code == 403


def test_faculty_submit_flow_via_form(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    data = {"action": "submit"}
    for st in ids.students:
        data[f"status_{st.id}"] = "present"
    r = client.post(f"/faculty/attendance/{ids.period.id}?date={s.date.isoformat()}", data=data)
    assert r.status_code == 302
    db.session.refresh(s)
    assert s.status == "submitted"


def test_form_submit_blocked_when_unmarked(client, ids):
    login(client, "fac1", "Faculty@123")
    s = _draft_session(ids)
    r = client.post(f"/faculty/attendance/{ids.period.id}?date={s.date.isoformat()}",
                    data={"action": "submit", f"status_{ids.students[0].id}": "present"},
                    follow_redirects=True)
    assert b"still unmarked" in r.data
    db.session.refresh(s)
    assert s.status == "draft"


def test_admin_stats_endpoint_shape(client, ids):
    login(client, "admin", "Admin@12345")
    body = client.get("/api/stats/admin").get_json()
    assert body["ok"] is True and len(body["daily"]) == 14
    assert "departments" in body


def test_previous_submitted_attendance_remains_viewable(client, ids):
    """Faculty can view past sessions even outside the correction window (read-only)."""
    login(client, "fac1", "Faculty@123")
    old_day = monday_weeks_ago(9)  # ~2 months ago, well outside the 7-day window
    s = att.get_or_create_session(ids.period, old_day, ids.fac.id)
    att.save_draft(s, {str(r.student_id): {"status": "present"} for r in s.records}, ids.fac.id)
    att.submit(s, ids.fac.id)
    r = client.get(f"/faculty/attendance/{ids.period.id}?date={old_day.isoformat()}")
    assert r.status_code == 200
    assert b"Submitted attendance is read-only" in r.data


def test_new_session_outside_window_is_refused(client, ids):
    login(client, "fac1", "Faculty@123")
    old_day = monday_weeks_ago(9)
    r = client.get(f"/faculty/attendance/{ids.period.id}?date={old_day.isoformat()}", follow_redirects=True)
    assert b"correction window" in r.data


def test_anonymous_error_page_renders(client):
    r = client.get("/definitely-not-a-page")
    assert r.status_code == 404
    assert b"does not exist" in r.data


def test_session_cannot_be_created_on_wrong_weekday(ids):
    from app.services import attendance_service as svc
    # The seeded period is on Monday (weekday 0). Pick the nearest Tuesday.
    tuesday = date.today()
    while tuesday.weekday() != 1:
        tuesday -= timedelta(days=1)
    import pytest
    with pytest.raises(svc.AttendanceError, match="not scheduled"):
        svc.get_or_create_session(ids.period, tuesday, ids.fac.id)
