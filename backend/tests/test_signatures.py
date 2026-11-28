import base64

import pytest

from app.models import AuditLog, UserPublicKey
from tools.signed_client import SignatureError


def test_signed_request_accepted(users):
    assert users.admin.get("/me").status_code == 200


def test_unsigned_request_rejected(users):
    r = users.http.get("/api/v1/departments", headers={"Authorization": f"Bearer {users.admin.access}"})
    assert r.status_code == 401


def test_tampered_body_rejected(users):
    c = users.admin
    body = b'{"code":"CS","name":"Computer Science"}'
    headers, _ = c.build_headers("POST", "/api/v1/departments", body)
    evil = b'{"code":"CS","name":"Computer Science!"}'
    r = users.http.post("/api/v1/departments", content=evil, headers=headers)
    assert r.status_code == 401
    db = users.db()
    assert db.query(AuditLog).filter_by(action="signature.invalid").count() == 1
    db.close()


def test_tampered_path_rejected(users):
    c = users.admin
    headers, _ = c.build_headers("GET", "/api/v1/departments", b"")
    r = users.http.get("/api/v1/users", headers=headers)
    assert r.status_code == 401


def test_tampered_method_rejected(users):
    c = users.admin
    headers, _ = c.build_headers("GET", "/api/v1/users", b"")
    assert users.http.post("/api/v1/users", content=b"", headers=headers).status_code == 401


def test_replayed_request_rejected(users):
    c = users.admin
    headers, _ = c.build_headers("GET", "/api/v1/departments", b"")
    assert users.http.get("/api/v1/departments", headers=headers).status_code == 200
    assert users.http.get("/api/v1/departments", headers=headers).status_code == 401
    db = users.db()
    assert db.query(AuditLog).filter_by(action="signature.replay").count() == 1
    db.close()


def test_stale_timestamp_rejected(users):
    c = users.admin
    headers, _ = c.build_headers("GET", "/api/v1/departments", b"", ts=users.clock() - 3600)
    assert users.http.get("/api/v1/departments", headers=headers).status_code == 401


def test_other_users_key_rejected(users):
    """A valid signature from hr's key cannot be used with admin's token."""
    hr, admin = users.hr, users.admin
    headers, _ = hr.build_headers("GET", "/api/v1/users", b"")
    headers["Authorization"] = f"Bearer {admin.access}"
    assert users.http.get("/api/v1/users", headers=headers).status_code == 401


def test_revoked_key_rejected(users):
    c = users.admin
    r = users.http.post(f"/api/v1/auth/keys/{c.key_id}/revoke", headers={"Authorization": f"Bearer {c.access}"})
    assert r.status_code == 200
    assert c.get("/departments").status_code == 401


def test_server_response_signature_verified_and_tamper_detected(users):
    c = users.admin
    headers, nonce = c.build_headers("GET", "/api/v1/departments", b"")
    r = users.http.get("/api/v1/departments", headers=headers)
    c.check_response(r, nonce)  # genuine response verifies

    class Tampered:
        status_code = r.status_code
        content = r.content.replace(b"[", b"[{}", 1)
        headers = r.headers
    with pytest.raises(SignatureError):
        c.check_response(Tampered, nonce)

    class WrongNonce(Tampered):
        content = r.content
    with pytest.raises(SignatureError):
        c.check_response(WrongNonce, "another-nonce")


def test_signature_stored_for_sensitive_actions(users):
    r = users.admin.post("/users", {"username": "newuser1", "password": "Another-Long-Pass-7", "role": "HR_OFFICER"})
    assert r.status_code == 201
    db = users.db()
    row = db.query(AuditLog).filter_by(action="user.create").one()
    assert row.request_signature and row.signature_key_id == users.admin.key_id
    base64.b64decode(row.request_signature)
    db.close()
