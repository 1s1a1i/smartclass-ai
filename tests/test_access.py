from tests.conftest import login


def test_unauthenticated_pages_redirect_to_login(client):
    for path in ["/admin/", "/faculty/", "/student/", "/hod/", "/reports/"]:
        r = client.get(path)
        assert r.status_code == 302 and "login" in r.headers["Location"], path


def test_student_cannot_reach_admin_or_faculty_pages(client):
    login(client, "cse01", "Student@123")
    assert client.get("/admin/").status_code == 403
    assert client.get("/faculty/").status_code == 403
    assert client.get("/student/").status_code == 200


def test_faculty_cannot_use_another_faculty_period(client, ids):
    login(client, "fac2", "Faculty@123")
    assert client.get(f"/faculty/attendance/{ids.period.id}").status_code == 403


def test_faculty_cannot_open_admin(client):
    login(client, "fac1", "Faculty@123")
    assert client.get("/admin/students").status_code == 403
