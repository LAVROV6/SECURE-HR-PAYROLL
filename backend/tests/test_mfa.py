"""Two-factor authentication (TOTP, RFC 6238) - the course's 'two-factor user access control'."""
import pytest

from app import mfa
from app.models import AuditLog, MfaRecoveryCode, User
from tests.conftest import PW
from tools.signed_client import SignedClient

API = "/api/v1"


def _password(env, name="hr1"):
    r = env.http.post(f"{API}/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()


def _verify(env, token, **kw):
    return env.http.post(f"{API}/auth/mfa/verify", json={"mfa_token": token, **kw})


def test_rfc6238_reference_vector():
    # RFC 6238 Appendix B, SHA-1, T = 59 s -> 94287082 (8 digits); the 6-digit code is its last six digits
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32("12345678901234567890")
    assert mfa.hotp(secret, 59 // 30) == "287082"
    assert mfa.hotp(secret, 1111111109 // 30) == "081804"


def test_enrolment_then_login_with_code(env):
    d = _password(env)
    s = env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": d["mfa_token"]}).json()
    assert s["otpauth_uri"].startswith("otpauth://totp/") and len(s["secret"]) == 32
    code = mfa.hotp(s["secret"], int(env.clock()) // 30)
    r = _verify(env, d["mfa_token"], code=code)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["access_token"] and len(out["recovery_codes"]) == 8
    db = env.db()
    u = db.query(User).filter_by(username="hr1").one()
    assert u.totp_enabled
    assert s["secret"].encode() not in u.totp_secret  # stored as AES-GCM ciphertext
    assert mfa.unseal(u.totp_secret) == s["secret"]
    assert db.query(MfaRecoveryCode).filter_by(user_id=u.id).count() == 8
    assert all(out["recovery_codes"][0].replace("-", "") not in rc.code_hash
               for rc in db.query(MfaRecoveryCode).all())
    assert db.query(AuditLog).filter_by(action="auth.mfa_enroll", result="SUCCESS").count() == 1
    db.close()
    # next sign-in: already enrolled, setup refused
    env.clock.advance()
    d2 = _password(env)
    assert d2["mfa_enrolled"] is True
    assert env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": d2["mfa_token"]}).status_code == 409
    assert _verify(env, d2["mfa_token"], code=mfa.hotp(s["secret"], int(env.clock()) // 30)).status_code == 200


def test_wrong_code_rejected_and_audited(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    env.clock.advance()
    d = _password(env)
    r = _verify(env, d["mfa_token"], code="000000" if c.totp_code("hr1") != "000000" else "111111")
    assert r.status_code == 401
    db = env.db()
    assert db.query(AuditLog).filter_by(action="auth.mfa", result="FAILURE").count() == 1
    db.close()


def test_code_cannot_be_replayed(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    secret = env.http._totp["hr1"][0]
    env.clock.advance(60)
    code = mfa.hotp(secret, int(env.clock()) // 30)
    assert _verify(env, _password(env)["mfa_token"], code=code).status_code == 200
    assert _verify(env, _password(env)["mfa_token"], code=code).status_code == 401  # same code again


def test_old_code_outside_window_rejected(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    secret = env.http._totp["hr1"][0]
    old = mfa.hotp(secret, int(env.clock()) // 30 + 1)
    env.clock.advance(300)
    assert _verify(env, _password(env)["mfa_token"], code=old).status_code == 401


def test_password_then_wrong_codes_lock_the_account(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    env.clock.advance()
    token = _password(env)["mfa_token"]
    for _ in range(5):
        assert _verify(env, token, code="12345x").status_code == 401
    # locked: even a correct code is refused, and so is the password step's token
    assert _verify(env, token, code=c.totp_code("hr1")).status_code == 401
    assert env.http.post(f"{API}/auth/login", json={"username": "hr1", "password": PW}).status_code == 401


def test_recovery_code_is_single_use(env):
    c = SignedClient(env.http, clock=env.clock)
    c.full_login("hr1", PW)
    rc = c.recovery_codes[0]
    env.clock.advance()
    r = _verify(env, _password(env)["mfa_token"], recovery_code=rc.upper())
    assert r.status_code == 200 and r.json()["recovery_codes_left"] == 7
    assert _verify(env, _password(env)["mfa_token"], recovery_code=rc).status_code == 401


def test_recovery_code_not_accepted_before_enrolment(env):
    d = _password(env)
    env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": d["mfa_token"]})
    assert _verify(env, d["mfa_token"], recovery_code="abcde-12345").status_code == 401


@pytest.mark.parametrize("token", ["", "not-a-jwt"])
def test_invalid_or_wrong_type_token(env, token):
    assert _verify(env, token, code="123456").status_code == 401
    assert env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": token}).status_code == 401


def test_access_token_cannot_be_used_as_mfa_token(users):
    assert _verify(users, users.hr.access, code="123456").status_code == 401


def test_admin_resets_mfa(users):
    hr_id = users.admin.get("/users").json()
    hr_id = next(u["id"] for u in hr_id if u["username"] == "hr1")
    assert next(u for u in users.admin.get("/users").json() if u["username"] == "hr1")["mfa_enabled"] is True
    r = users.admin.post(f"/users/{hr_id}/reset-mfa", {})
    assert r.status_code == 200, r.text
    assert users.hr.get("/employees").status_code == 401  # sessions and signing keys ended
    users.clock.advance()
    assert _password(users)["mfa_enrolled"] is False
    db = users.db()
    assert db.query(AuditLog).filter_by(action="user.reset_mfa", result="SUCCESS").one().request_signature
    db.close()


def test_reset_mfa_rbac_and_self_guard(users):
    admin_id = next(u["id"] for u in users.admin.get("/users").json() if u["username"] == "admin1")
    assert users.admin.post(f"/users/{admin_id}/reset-mfa", {}).status_code == 400
    assert users.hr.post(f"/users/{admin_id}/reset-mfa", {}).status_code == 403
    assert users.fin.post(f"/users/{admin_id}/reset-mfa", {}).status_code == 403


def test_setup_is_idempotent_until_enrolment_completes(env):
    d = _password(env)
    a = env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": d["mfa_token"]}).json()["secret"]
    b = env.http.post(f"{API}/auth/mfa/setup", json={"mfa_token": d["mfa_token"]}).json()["secret"]
    assert a == b  # a double request (e.g. React StrictMode) must not swap the secret behind the QR code
    assert _verify(env, d["mfa_token"], code=mfa.hotp(a, int(env.clock()) // 30)).status_code == 200
