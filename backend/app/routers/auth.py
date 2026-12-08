import base64
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import mfa, rate_limit, security
from ..audit import audit, client_ip
from ..config import settings
from ..crypto import key_fingerprint, load_public_key, server_public_pem
from ..db import get_db
from ..deps import access_user, signed_user, user_permissions
from ..models import MfaRecoveryCode, PasswordResetRequest, RefreshToken, User, UserPublicKey
from ..security import DUMMY_HASH, hash_password, password_problem, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
GENERIC = "Invalid credentials"


class LoginIn(BaseModel):
    username: str
    password: str


class MfaSetupIn(BaseModel):
    mfa_token: str = Field(max_length=2000)


class MfaVerifyIn(BaseModel):
    mfa_token: str = Field(max_length=2000)
    code: str | None = Field(default=None, max_length=12)
    recovery_code: str | None = Field(default=None, max_length=32)


class RefreshIn(BaseModel):
    refresh_token: str


class KeyIn(BaseModel):
    public_key_pem: str
    device_label: str | None = None


class ResetRequestIn(BaseModel):
    username: str = Field(max_length=100)
    public_key_pem: str = Field(max_length=4000)  # requester's RSA-OAEP public key (>= 2048 bits)


class ResetStatusIn(BaseModel):
    request_id: str = Field(max_length=64)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


def _register_failure(db, user):
    user.failed_count += 1
    if user.failed_count >= settings.max_failures:
        user.locked_until = datetime.utcnow() + timedelta(minutes=settings.lock_minutes)
        user.failed_count = 0


def _issue_tokens(db, user):
    access = security.create_token(user.id, user.role.name, "access", settings.access_minutes)
    raw, h = security.new_refresh_token()
    db.add(RefreshToken(user_id=user.id, token_hash=h,
                        expires_at=datetime.utcnow() + timedelta(days=settings.refresh_days)))
    return {"access_token": access, "refresh_token": raw, "token_type": "bearer",
            "role": user.role.name, "username": user.username, "permissions": sorted(user_permissions(user)),
            "must_change_password": user.must_change_password}


@router.get("/server-key")
def server_key():
    return {"public_key_pem": server_public_pem(), "algorithm": "RSASSA-PKCS1-v1_5-SHA256"}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    if not rate_limit.allow(f"login:{client_ip(request)}", settings.login_rate_limit):
        audit(db, "auth.login", "DENIED", request=request, username_attempted=body.username[:100],
              failure_reason="rate limited")
        db.commit()
        raise HTTPException(429, "Too many attempts")
    user = db.query(User).filter_by(username=body.username).first()
    if user is None:
        verify_password(DUMMY_HASH, body.password)  # equalise timing
        audit(db, "auth.login", "FAILURE", request=request, username_attempted=body.username[:100],
              failure_reason="bad credentials")
        db.commit()
        raise HTTPException(401, GENERIC)
    locked = user.locked_until and user.locked_until > datetime.utcnow()
    if locked or not user.is_active or not verify_password(user.password_hash, body.password):
        if not locked:
            _register_failure(db, user)
        audit(db, "auth.login", "FAILURE", user=user, request=request,
              username_attempted=body.username[:100], failure_reason="locked" if locked else "bad credentials")
        db.commit()
        raise HTTPException(401, GENERIC)
    # Factor 1 passed. No session yet: the client must now prove factor 2 (TOTP) with this short-lived token.
    audit(db, "auth.password", "SUCCESS", user=user, request=request)
    db.commit()
    return {"mfa_required": True, "mfa_enrolled": bool(user.totp_enabled),
            "mfa_token": security.create_token(user.id, user.role.name, "mfa", settings.mfa_token_minutes)}


def _mfa_user(db, request, token: str, limited: bool = True) -> User:
    # Code guessing is stopped mainly by the lock-out (failures count like wrong passwords); the per-IP limit is
    # a second line, twice the password limit because one sign-in can need two requests (setup + verify).
    if limited and not rate_limit.allow(f"mfa:{client_ip(request)}", 2 * settings.login_rate_limit):
        raise HTTPException(429, "Too many attempts")
    data = security.decode_token(token, "mfa")
    user = db.get(User, int(data["sub"])) if data else None
    locked = user is not None and user.locked_until and user.locked_until > datetime.utcnow()
    if user is None or not user.is_active or locked:
        raise HTTPException(401, "Sign-in expired or not allowed: enter your password again")
    return user


@router.post("/mfa/setup")
def mfa_setup(body: MfaSetupIn, request: Request, db: Session = Depends(get_db)):
    """First sign-in only: creates the user's TOTP secret (stored encrypted, not yet active) and returns it once
    for the authenticator app. It becomes active when /mfa/verify accepts a code made from it."""
    user = _mfa_user(db, request, body.mfa_token, limited=False)  # needs a fresh factor-1 token anyway
    if user.totp_enabled:
        raise HTTPException(409, "Two-factor authentication is already set up for this account")
    if user.totp_secret is not None:  # enrolment started but not finished: show the same secret again
        secret = mfa.unseal(user.totp_secret)
    else:
        secret = mfa.new_secret()
        user.totp_secret, user.totp_last_step = mfa.seal(secret), 0
        audit(db, "auth.mfa_setup", "SUCCESS", user=user, request=request)
        db.commit()
    return {"secret": secret, "otpauth_uri": mfa.provisioning_uri(secret, user.username, settings.mfa_issuer),
            "issuer": settings.mfa_issuer, "digits": mfa.DIGITS, "period": mfa.PERIOD}


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, request: Request, db: Session = Depends(get_db)):
    """Factor 2. Accepts a 6-digit TOTP code (each code once) or, after enrolment, a single-use recovery code.
    Failures count towards the same lock-out as wrong passwords."""
    user = _mfa_user(db, request, body.mfa_token)
    if user.totp_secret is None:
        raise HTTPException(409, "Set up two-factor authentication first")
    method, recovery = None, None
    if body.code:
        step = mfa.match_step(mfa.unseal(user.totp_secret), body.code, user.totp_last_step)
        if step is not None:
            user.totp_last_step, method = step, "totp"
    elif body.recovery_code and user.totp_enabled:
        h = mfa.hash_recovery(body.recovery_code)
        rc = db.query(MfaRecoveryCode).filter_by(user_id=user.id, code_hash=h, used_at=None).first()
        if rc is not None:
            rc.used_at, method = datetime.utcnow(), "recovery_code"
    if method is None:
        _register_failure(db, user)
        audit(db, "auth.mfa", "FAILURE", user=user, request=request, username_attempted=user.username,
              failure_reason="bad second factor")
        db.commit()
        raise HTTPException(401, "Invalid code")
    codes = None
    if not user.totp_enabled:
        user.totp_enabled = True
        db.query(MfaRecoveryCode).filter_by(user_id=user.id).delete()
        codes = mfa.new_recovery_codes()
        for c in codes:
            db.add(MfaRecoveryCode(user_id=user.id, code_hash=mfa.hash_recovery(c)))
        audit(db, "auth.mfa_enroll", "SUCCESS", user=user, request=request)
    user.failed_count = 0
    user.last_login_at = datetime.utcnow()
    result = _issue_tokens(db, user)
    if codes:
        result["recovery_codes"] = codes  # shown once; only hashes are stored
    if method == "recovery_code":
        db.flush()
        result["recovery_codes_left"] = db.query(MfaRecoveryCode).filter_by(user_id=user.id, used_at=None).count()
    audit(db, "auth.login", "SUCCESS", user=user, request=request, details={"second_factor": method})
    db.commit()
    return result


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    tok = db.query(RefreshToken).filter_by(token_hash=security.hash_refresh(body.refresh_token)).first()
    if tok is None or tok.expires_at < datetime.utcnow():
        raise HTTPException(401, "Invalid refresh token")
    user = db.get(User, tok.user_id)
    if tok.revoked_at is not None:  # reuse of a rotated token: assume theft, revoke everything
        for t in db.query(RefreshToken).filter_by(user_id=tok.user_id, revoked_at=None):
            t.revoked_at = datetime.utcnow()
        audit(db, "auth.token_reuse", "DENIED", user=user, request=request)
        db.commit()
        raise HTTPException(401, "Invalid refresh token")
    if user is None or not user.is_active:
        raise HTTPException(401, "Invalid refresh token")
    tok.revoked_at = datetime.utcnow()
    result = _issue_tokens(db, user)
    audit(db, "auth.token_refresh", "SUCCESS", user=user, request=request)
    db.commit()
    return result


@router.post("/logout")
def logout(request: Request, user: User = Depends(access_user), db: Session = Depends(get_db)):
    for t in db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None):
        t.revoked_at = datetime.utcnow()
    audit(db, "auth.logout", "SUCCESS", user=user, request=request)
    db.commit()
    return {"ok": True}


@router.post("/keys")
def register_key(body: KeyIn, request: Request, user: User = Depends(access_user),
                 db: Session = Depends(get_db)):
    try:
        load_public_key(body.public_key_pem)
    except Exception:
        raise HTTPException(422, "A valid RSA public key (PEM, >= 2048 bits) is required")
    key_id = uuid.uuid4().hex
    db.add(UserPublicKey(user_id=user.id, key_id=key_id, public_key_pem=body.public_key_pem,
                         device_label=(body.device_label or "")[:100]))
    audit(db, "auth.key_register", "SUCCESS", user=user, request=request, resource_type="public_key",
          resource_id=key_id)
    db.commit()
    return {"key_id": key_id}


@router.post("/keys/{key_id}/revoke")
def revoke_key(key_id: str, request: Request, user: User = Depends(access_user),
               db: Session = Depends(get_db)):
    key = db.query(UserPublicKey).filter_by(key_id=key_id, user_id=user.id, revoked_at=None).first()
    if key is None:
        raise HTTPException(404, "Not found")
    key.revoked_at = datetime.utcnow()
    audit(db, "auth.key_revoke", "SUCCESS", user=user, request=request, resource_type="public_key",
          resource_id=key_id)
    db.commit()
    return {"ok": True}


# ---- forgot password: request -> admin assigns a temporary password -> requester collects it ----
@router.post("/password-reset")
def request_password_reset(body: ResetRequestIn, request: Request, db: Session = Depends(get_db)):
    """Unauthenticated. The response is identical whether or not the username exists."""
    if not rate_limit.allow(f"reset:{client_ip(request)}", settings.login_rate_limit):
        raise HTTPException(429, "Too many attempts")
    try:
        fingerprint = key_fingerprint(body.public_key_pem)
    except Exception:
        raise HTTPException(422, "A valid RSA public key (PEM, >= 2048 bits) is required")
    public_id = secrets.token_urlsafe(32)
    user = db.query(User).filter_by(username=body.username).first()
    if user is not None and user.is_active:
        db.add(PasswordResetRequest(public_id=public_id, user_id=user.id, public_key_pem=body.public_key_pem,
                                    key_fingerprint=fingerprint, status="PENDING"))
    audit(db, "auth.password_reset_request", "SUCCESS" if user is not None else "FAILURE", user=user,
          request=request, username_attempted=body.username[:100],
          failure_reason=None if user is not None else "unknown user")
    db.commit()
    return {"request_id": public_id, "key_fingerprint": fingerprint}


@router.post("/password-reset/status")
def password_reset_status(body: ResetStatusIn, request: Request, db: Session = Depends(get_db)):
    """The request_id is the requester's secret handle. An APPROVED request returns the temporary password
    as base64 RSA-OAEP ciphertext exactly once; only the matching private key can read it."""
    if not rate_limit.allow(f"reset:{client_ip(request)}", settings.login_rate_limit):
        raise HTTPException(429, "Too many attempts")
    r = db.query(PasswordResetRequest).filter_by(public_id=body.request_id).first()
    if r is None:
        return {"status": "PENDING"}  # unknown ids look pending, so they reveal nothing
    out = {"status": r.status}
    if r.status == "APPROVED":
        out["encrypted_password"] = base64.b64encode(r.encrypted_password).decode()
        out["algorithm"] = "RSA-OAEP-SHA256"
        r.status, r.encrypted_password = "COLLECTED", None
        audit(db, "auth.password_reset_collect", "SUCCESS", user=r.user, request=request,
              resource_type="password_reset_request", resource_id=r.id)
        db.commit()
    return out


@router.post("/change-password")
async def change_password(body: ChangePasswordIn, request: Request, db: Session = Depends(get_db)):
    user = await signed_user(request, db)
    if not verify_password(user.password_hash, body.current_password):
        audit(db, "auth.change_password", "FAILURE", user=user, request=request, failure_reason="bad current password")
        db.commit()
        raise HTTPException(400, "Current password is wrong")
    if problem := password_problem(body.new_password):
        raise HTTPException(422, problem)
    if body.new_password == body.current_password:
        raise HTTPException(422, "The new password must differ from the current one")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    audit(db, "auth.change_password", "SUCCESS", user=user, request=request, signed=True)
    db.commit()
    return {"ok": True}
