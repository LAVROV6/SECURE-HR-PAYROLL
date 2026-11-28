from app.models import AuditLog, User
from tests.conftest import PW
from tools.signed_client import SignedClient


def test_wrong_password_fails_and_is_audited(env):
    c = SignedClient(env.http, clock=env.clock)
    r = c.login("hr1", "wrong-password-123")
    assert r.status_code == 401
    db = env.db()
    row = db.query(AuditLog).filter_by(action="auth.login", result="FAILURE").one()
    assert row.username_attempted == "hr1"
    assert "wrong-password" not in str(row.__dict__)
    db.close()


def test_unknown_user_same_error(env):
    c = SignedClient(env.http, clock=env.clock)
    assert c.login("nobody", PW).status_code == 401
    assert c.login("hr1", "x").json() == c.login("nobody", "x").json()


def test_password_login_issues_tokens_and_is_audited(env):
    c = SignedClient(env.http, clock=env.clock)
    r = c.login("hr1", PW)
    assert r.status_code == 200
    d = r.json()
    assert d["access_token"] and d["refresh_token"] and d["role"] == "HR_OFFICER"
    assert "mfa_token" not in d
    db = env.db()
    assert db.query(AuditLog).filter_by(action="auth.login", result="SUCCESS").count() == 1
    u = db.query(User).filter_by(username="hr1").one()
    assert u.failed_count == 0 and u.last_login_at is not None
    db.close()


def test_successful_login_resets_failed_count(env):
    c = SignedClient(env.http, clock=env.clock)
    for _ in range(3):
        assert c.login("hr1", "bad-password-1234").status_code == 401
    assert c.login("hr1", PW).status_code == 200
    db = env.db()
    assert db.query(User).filter_by(username="hr1").one().failed_count == 0
    db.close()


def test_mfa_endpoints_removed(env):
    for path in ("/api/v1/auth/mfa/enroll", "/api/v1/auth/mfa/verify"):
        assert env.http.post(path, json={}).status_code == 404


def test_lockout_after_repeated_failures(env):
    c = SignedClient(env.http, clock=env.clock)
    for _ in range(5):
        assert c.login("hr1", "bad-password-1234").status_code == 401
    # even the correct password is refused while locked
    assert c.login("hr1", PW).status_code == 401


def test_refresh_rotation_and_reuse_detection(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    old = c.refresh
    r = env.http.post("/api/v1/auth/refresh", json={"refresh_token": old})
    assert r.status_code == 200
    new = r.json()["refresh_token"]
    assert env.http.post("/api/v1/auth/refresh", json={"refresh_token": old}).status_code == 401
    # reuse revoked the whole family
    assert env.http.post("/api/v1/auth/refresh", json={"refresh_token": new}).status_code == 401
