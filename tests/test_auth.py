from app.extensions import db
from app.models import AuditLog, User
from app.security import login_limiter
from tests.conftest import login


def test_login_and_logout(client):
    r = login(client, "admin", "Admin@12345")
    assert r.status_code == 302
    assert client.get("/admin/").status_code == 200
    client.post("/auth/logout")
    assert client.get("/admin/").status_code == 302  # back to login


def test_wrong_password_rejected(client):
    r = login(client, "admin", "wrong")
    assert r.status_code == 401
    assert b"Invalid username or password" in r.data


def test_passwords_are_hashed(app):
    u = User.query.filter_by(username="admin").one()
    assert u.password_hash != "Admin@12345"
    assert u.check_password("Admin@12345")


def test_login_rate_limiting(client, app):
    for _ in range(app.config["LOGIN_MAX_ATTEMPTS"]):
        login(client, "admin", "bad")
    r = login(client, "admin", "Admin@12345")  # even the right password is blocked now
    assert r.status_code == 429
    login_limiter._attempts.clear()


def test_deactivated_account_cannot_login(client):
    u = User.query.filter_by(username="admin").one()
    u.is_active_account = False
    db.session.commit()
    r = login(client, "admin", "Admin@12345")
    assert r.status_code == 403
    u.is_active_account = True
    db.session.commit()


def test_forced_password_change_redirects(client):
    u = User.query.filter_by(username="admin").one()
    u.must_change_password = True
    db.session.commit()
    login(client, "admin", "Admin@12345")
    r = client.get("/admin/")
    assert r.status_code == 302 and "change-password" in r.headers["Location"]
    u.must_change_password = False
    db.session.commit()


def test_change_password_flow(client):
    login(client, "admin", "Admin@12345")
    r = client.post("/auth/change-password", data={
        "current_password": "Admin@12345", "new_password": "NewPass@999", "confirm_password": "NewPass@999"})
    assert r.status_code == 302
    client.post("/auth/logout")
    assert login(client, "admin", "NewPass@999").status_code == 302
    assert AuditLog.query.filter_by(action="auth.change_password").count() == 1
