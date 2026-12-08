"""Forgot password -> admin assigns a temporary password (delivered with RSA-OAEP) -> forced change.
RSA protects the temporary password in transit/at rest; Argon2id is what the login checks."""
import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.crypto import key_fingerprint, rsa_decrypt, rsa_encrypt
from app.models import AuditLog, PasswordResetRequest, User
from app.security import hash_password, password_problem, verify_password
from tests.conftest import PW
from tools.signed_client import SignedClient

TEMP = "Temp-Pass-2026"
NEW = "Brand-New-Pass-77"
API = "/api/v1"


def _keypair(bits=2048):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    pem = priv.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv, pem


# ---------- RSA-OAEP primitives ----------
def test_rsa_oaep_roundtrip_with_private_key():
    priv, pem = _keypair()
    ct = rsa_encrypt(pem, TEMP)
    assert TEMP.encode() not in ct and len(ct) == 256  # 2048-bit modulus
    assert rsa_decrypt(priv, ct) == TEMP
    assert rsa_encrypt(pem, TEMP) != ct  # OAEP is randomised


def test_rsa_oaep_wrong_private_key_cannot_decrypt():
    _, pem = _keypair()
    other, _ = _keypair()
    with pytest.raises(ValueError):
        rsa_decrypt(other, rsa_encrypt(pem, TEMP))


def test_rsa_keys_below_2048_bits_rejected():
    _, small = _keypair(1024)
    with pytest.raises(ValueError):
        rsa_encrypt(small, TEMP)


# ---------- Argon2id + policy ----------
def test_argon2id_hash_and_verify():
    h = hash_password(TEMP)
    assert h.startswith("$argon2id$") and TEMP not in h
    assert verify_password(h, TEMP) and not verify_password(h, "Temp-Pass-2027")
    assert hash_password(TEMP) != h  # salted


@pytest.mark.parametrize("pw,ok", [("Abcdefg1", True), ("Abcdef1", False), ("abcdefg1", False),
                                   ("ABCDEFG1", False), ("Abcdefgh", False)])
def test_password_policy(pw, ok):
    assert (password_problem(pw) is None) is ok


# ---------- workflow ----------
def _request_reset(env, username="hr1"):
    priv, pem = _keypair()
    r = env.http.post(f"{API}/auth/password-reset", json={"username": username, "public_key_pem": pem})
    assert r.status_code == 200, r.text
    assert r.json()["key_fingerprint"] == key_fingerprint(pem)
    return priv, r.json()["request_id"]


def _pending_id(admin):
    rows = admin.get("/password-reset-requests").json()
    return rows[0]["id"]


def test_full_reset_flow(users):
    priv, rid = _request_reset(users)
    assert users.http.post(f"{API}/auth/password-reset/status", json={"request_id": rid}).json() == {"status": "PENDING"}
    rows = users.admin.get("/password-reset-requests").json()
    assert rows[0]["username"] == "hr1" and len(rows[0]["key_fingerprint"]) == 64
    req = rows[0]["id"]

    assert users.admin.post(f"/password-reset-requests/{req}/approve", {"password": TEMP}).status_code == 422  # not verified
    assert users.admin.post(f"/password-reset-requests/{req}/approve",
                            {"password": "weakpassword", "fingerprint_verified": True}).status_code == 422
    r = users.admin.post(f"/password-reset-requests/{req}/approve", {"password": TEMP, "fingerprint_verified": True})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"

    # nothing stores the plaintext: the row holds ciphertext, users holds an Argon2id hash
    db = users.db()
    row = db.get(PasswordResetRequest, req)
    assert row.encrypted_password and TEMP.encode() not in row.encrypted_password
    assert db.query(User).filter_by(username="hr1").one().password_hash.startswith("$argon2id$")
    assert not any(TEMP in str(a.__dict__) for a in db.query(AuditLog))
    db.close()

    # the requester decrypts with their private key, exactly once
    s = users.http.post(f"{API}/auth/password-reset/status", json={"request_id": rid}).json()
    assert s["status"] == "APPROVED" and s["algorithm"] == "RSA-OAEP-SHA256"
    assert rsa_decrypt(priv, base64.b64decode(s["encrypted_password"])) == TEMP
    again = users.http.post(f"{API}/auth/password-reset/status", json={"request_id": rid}).json()
    assert again == {"status": "COLLECTED"}
    db = users.db()
    assert db.get(PasswordResetRequest, req).encrypted_password is None
    db.close()

    # old password dead; temporary password logs in but only change-password is allowed
    assert users.http.post(f"{API}/auth/login", json={"username": "hr1", "password": PW}).status_code == 401
    c = SignedClient(users.http, clock=users.clock)
    assert c.full_login("hr1", TEMP).json()["must_change_password"] is True
    users.clock.advance()
    r = c.get("/employees")
    assert r.status_code == 403 and r.json()["detail"] == "Password change required"
    assert c.post("/auth/change-password", {"current_password": "nope", "new_password": NEW}).status_code == 400
    assert c.post("/auth/change-password", {"current_password": TEMP, "new_password": "short1A"}).status_code == 422
    assert c.post("/auth/change-password", {"current_password": TEMP, "new_password": NEW}).status_code == 200
    assert c.get("/employees").status_code == 200

    db = users.db()
    u = db.query(User).filter_by(username="hr1").one()
    assert u.must_change_password is False and verify_password(u.password_hash, NEW)
    db.close()
    assert users.http.post(f"{API}/auth/login", json={"username": "hr1", "password": TEMP}).status_code == 401


def test_only_admin_can_review_requests(users):
    _request_reset(users)
    req = _pending_id(users.admin)
    assert users.hr.get("/password-reset-requests").status_code == 403
    assert users.fin.post(f"/password-reset-requests/{req}/approve",
                          {"password": TEMP, "fingerprint_verified": True}).status_code == 403
    assert users.http.post(f"{API}/password-reset-requests/{req}/approve",
                           json={"password": TEMP, "fingerprint_verified": True}).status_code == 401


def test_reject_and_no_double_decision(users):
    _, rid = _request_reset(users)
    req = _pending_id(users.admin)
    assert users.admin.post(f"/password-reset-requests/{req}/reject", {}).json()["status"] == "REJECTED"
    assert users.admin.post(f"/password-reset-requests/{req}/approve",
                            {"password": TEMP, "fingerprint_verified": True}).status_code == 409
    assert users.http.post(f"{API}/auth/password-reset/status", json={"request_id": rid}).json() == {"status": "REJECTED"}
    assert users.http.post(f"{API}/auth/login", json={"username": "hr1", "password": PW}).status_code == 200


def test_unknown_user_is_indistinguishable(env):
    _, pem = _keypair()
    a = env.http.post(f"{API}/auth/password-reset", json={"username": "nobody", "public_key_pem": pem})
    b = env.http.post(f"{API}/auth/password-reset", json={"username": "hr1", "public_key_pem": pem})
    assert a.status_code == b.status_code == 200 and a.json().keys() == b.json().keys()
    assert env.http.post(f"{API}/auth/password-reset/status",
                         json={"request_id": a.json()["request_id"]}).json() == {"status": "PENDING"}
    db = env.db()
    assert db.query(PasswordResetRequest).count() == 1
    db.close()


def test_reset_request_rejects_weak_or_bogus_keys(env):
    _, small = _keypair(1024)
    for pem in (small, "not a key"):
        assert env.http.post(f"{API}/auth/password-reset",
                             json={"username": "hr1", "public_key_pem": pem}).status_code == 422


def test_admin_direct_reset_also_forces_change(users):
    uid = [u for u in users.admin.get("/users").json() if u["username"] == "hr1"][0]["id"]
    assert users.admin.post(f"/users/{uid}/reset-password", {"password": TEMP}).status_code == 200
    users.clock.advance()
    r = SignedClient(users.http, clock=users.clock).full_login("hr1", TEMP)
    assert r.json()["must_change_password"] is True

