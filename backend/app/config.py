import base64
import os
from pathlib import Path


def _load_env_file(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines). Real environment variables always win,
    so tests and production service files can override anything in .env."""
    if os.environ.get("HR_SKIP_DOTENV") == "1" or not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(Path(os.environ.get("HR_ENV_FILE", Path(__file__).resolve().parent.parent / ".env")))


class Settings:
    def __init__(self):
        self.database_url = os.environ.get("DATABASE_URL", "sqlite:///./dev.db")
        mk = os.environ.get("FIELD_MASTER_KEY", "")
        if not mk:
            raise RuntimeError("FIELD_MASTER_KEY is not set (see .env.example)")
        self.master_key = base64.b64decode(mk)
        if len(self.master_key) != 32:
            raise RuntimeError("FIELD_MASTER_KEY must be 32 bytes, base64 encoded")
        self.jwt_secret = os.environ.get("JWT_SECRET", "")
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set and at least 32 characters")
        self.server_key_path = os.environ.get("SERVER_PRIVATE_KEY_PATH", "./server_rsa_private.pem")
        self.cors_origins = [o for o in os.environ.get("CORS_ORIGINS", "").split(",") if o]
        self.signature_required = os.environ.get("SIGNATURE_REQUIRED", "true").lower() == "true"
        self.ts_window = int(os.environ.get("SIGNATURE_WINDOW_SECONDS", "120"))
        self.access_minutes = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
        self.refresh_days = int(os.environ.get("REFRESH_TOKEN_DAYS", "7"))
        self.login_rate_limit = int(os.environ.get("LOGIN_RATE_LIMIT_PER_MIN", "10"))
        self.max_failures = int(os.environ.get("MAX_FAILED_LOGINS", "5"))
        self.lock_minutes = int(os.environ.get("LOCKOUT_MINUTES", "15"))
        self.mfa_issuer = os.environ.get("MFA_ISSUER", "University HR Payroll")
        self.mfa_token_minutes = int(os.environ.get("MFA_TOKEN_MINUTES", "5"))
        self.university_name = os.environ.get("UNIVERSITY_NAME", "University HR & Payroll")
        self.currency = os.environ.get("CURRENCY", "TRY")
        self.pdf_font_dir = os.environ.get("PDF_FONT_DIR", "/usr/share/fonts/truetype/dejavu")


settings = Settings()
