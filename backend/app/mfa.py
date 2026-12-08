"""Second authentication factor: time-based one-time passwords (TOTP, RFC 6238 / HOTP RFC 4226).

* 160-bit random secret per user, shown once at enrolment (QR code / Base32 text for an authenticator app).
* Stored only as AES-256-GCM ciphertext (crypto.encrypt with purpose "totp"), never in plain text.
* Codes: HMAC-SHA1, 6 digits, 30-second steps, +/- 1 step tolerated for clock drift.
* Replay protection: a step at or below users.totp_last_step is refused, so each code works once.
* Recovery codes: 8 random single-use codes, stored as HMAC-SHA256 hashes, shown once.
Uses only the standard library and the project's own crypto module."""
import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

from . import security
from .crypto import _derive, decrypt, encrypt

DIGITS, PERIOD, DRIFT = 6, 30, 1
RECOVERY_CODES = 8
PURPOSE = "totp"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()  # 32 Base32 characters


def seal(secret_b32: str) -> bytes:
    return encrypt(secret_b32, PURPOSE)


def unseal(blob: bytes) -> str:
    return decrypt(blob, PURPOSE)


def hotp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def current_step() -> int:
    return int(security.now_ts()) // PERIOD


def match_step(secret_b32: str, code: str, last_step: int) -> int | None:
    """Returns the matching step if `code` is valid now (within the drift window) and newer than last_step."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = current_step()
    for step in range(now - DRIFT, now + DRIFT + 1):
        if step > last_step and hmac.compare_digest(hotp(secret_b32, step), code):
            return step
    return None


def provisioning_uri(secret_b32: str, username: str, issuer: str) -> str:
    label = quote(f"{issuer}:{username}")
    return (f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}")


def _normalise_recovery(code: str) -> str:
    return (code or "").strip().replace("-", "").replace(" ", "").lower()


def hash_recovery(code: str) -> str:
    return hmac.new(_derive("mfa-recovery"), _normalise_recovery(code).encode(), hashlib.sha256).hexdigest()


def new_recovery_codes() -> list[str]:
    out = []
    for _ in range(RECOVERY_CODES):
        raw = secrets.token_hex(5)  # 40 bits each, single use
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out
