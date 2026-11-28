import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import rate_limit, security
from ..audit import audit, client_ip
from ..config import settings
from ..crypto import load_public_key, server_public_pem
from ..db import get_db
from ..deps import access_user, user_permissions
from ..models import RefreshToken, User, UserPublicKey
from ..security import DUMMY_HASH, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
GENERIC = "Invalid credentials"


class LoginIn(BaseModel):
    username: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class KeyIn(BaseModel):
    public_key_pem: str
    device_label: str | None = None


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
            "role": user.role.name, "username": user.username, "permissions": sorted(user_permissions(user))}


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
    user.failed_count = 0
    user.last_login_at = datetime.utcnow()
    result = _issue_tokens(db, user)
    audit(db, "auth.login", "SUCCESS", user=user, request=request)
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
