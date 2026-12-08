import hashlib
import secrets
import time
import uuid
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .config import settings
from .clock import utcnow

_ph = PasswordHasher()  # Argon2id by default
DUMMY_HASH = _ph.hash("dummy-password-for-timing")


def now_ts() -> float:
    return time.time()


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(h: str, pw: str) -> bool:
    try:
        return _ph.verify(h, pw)
    except (VerificationError, InvalidHashError):
        return False


PASSWORD_RULE = "At least 8 characters, including an uppercase letter, a lowercase letter and a digit."


def password_problem(pw: str) -> str | None:
    """Shared policy for every password an admin assigns or a user chooses; None means acceptable."""
    if len(pw) < 8 or len(pw) > 128 or not (any(c.isupper() for c in pw) and any(c.islower() for c in pw)
                                            and any(c.isdigit() for c in pw)):
        return PASSWORD_RULE
    return None


def create_token(user_id: int, role: str, typ: str, minutes: int) -> str:
    now = utcnow()
    payload = {"sub": str(user_id), "role": role, "typ": typ, "jti": uuid.uuid4().hex,
               "iat": now, "exp": now + timedelta(minutes=minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str, typ: str):
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return data if data.get("typ") == typ else None


def new_refresh_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def hash_refresh(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
