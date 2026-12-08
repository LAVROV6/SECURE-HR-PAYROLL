from . import security
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import audit
from .config import settings
from .crypto import sha256_hex, verify
from .db import get_db
from .models import RequestNonce, User, UserPublicKey
from .security import decode_token
from .clock import utcnow


def bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:] if h.lower().startswith("bearer ") else None


def user_from_token(request: Request, db: Session, typ: str) -> User:
    token = bearer(request)
    data = decode_token(token, typ) if token else None
    if not data:
        raise HTTPException(401, "Not authenticated")
    user = db.get(User, int(data["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(401, "Not authenticated")
    return user


def access_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Valid access token only (used by key registration and logout)."""
    return user_from_token(request, db, "access")


def _sig_fail(db, request, user, reason, action="signature.invalid"):
    audit(db, action, "DENIED", user=user, request=request, failure_reason=reason)
    db.commit()
    raise HTTPException(401, "Invalid or missing message signature")


async def verify_signature(request: Request, db: Session, user: User):
    if not settings.signature_required:
        return
    h = request.headers
    key_id, ts, nonce, sig = h.get("x-key-id"), h.get("x-timestamp"), h.get("x-nonce"), h.get("x-signature")
    if not (key_id and ts and nonce and sig) or len(nonce) > 64:
        _sig_fail(db, request, user, "missing headers")
    try:
        ts_i = int(ts)
    except ValueError:
        _sig_fail(db, request, user, "bad timestamp")
    if abs(security.now_ts() - ts_i) > settings.ts_window:
        _sig_fail(db, request, user, "stale timestamp")
    key = db.query(UserPublicKey).filter_by(key_id=key_id, user_id=user.id, revoked_at=None).first()
    if key is None:
        _sig_fail(db, request, user, "unknown or revoked key")
    body = await request.body()
    query = request.url.query
    path_q = request.url.path + ("?" + query if query else "")
    msg = "\n".join([request.method, path_q, ts, nonce, sha256_hex(body), str(user.id)]).encode()
    if not verify(key.public_key_pem, msg, sig):
        _sig_fail(db, request, user, "signature mismatch")
    # replay check happens only after the signature is valid, so attackers cannot burn nonces
    now = utcnow()
    db.query(RequestNonce).filter(RequestNonce.seen_at < now - timedelta(seconds=settings.ts_window * 2)).delete()
    try:
        db.add(RequestNonce(nonce=nonce, key_id=key_id, seen_at=now))
        db.commit()
    except IntegrityError:
        db.rollback()
        _sig_fail(db, request, user, "nonce reuse", action="signature.replay")


async def signed_user(request: Request, db: Session) -> User:
    user = user_from_token(request, db, "access")
    await verify_signature(request, db, user)
    return user


def user_permissions(user: User) -> set[str]:
    return {p.code for p in user.role.permissions}


def require_permission(code: str):
    async def dep(request: Request, db: Session = Depends(get_db)) -> User:
        user = await signed_user(request, db)
        if user.must_change_password:  # temporary password: only /auth/change-password is open
            raise HTTPException(403, "Password change required")
        if code not in user_permissions(user):
            audit(db, "access.denied", "DENIED", user=user, request=request,
                  failure_reason=f"missing {code}", details={"path": request.url.path})
            db.commit()
            raise HTTPException(403, "Forbidden")
        return user
    dep._permission = code
    return dep
