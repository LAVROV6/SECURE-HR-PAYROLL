"""Server-console two-factor reset, for a user (including the last administrator) who lost both the
authenticator app and the recovery codes. Run on the SERVER only, from backend/:
    venv/bin/python -m tools.reset_mfa admin1 [more ...]

Removes the TOTP secret and recovery codes, ends the user's sessions and revokes their signing keys - the same
as the admin "Reset 2FA" action in the web UI. The user sets up 2FA again at the next sign-in. Audit-logged.
"""
import sys

from app.audit import audit
from app.db import SessionLocal
from app.models import User
from app.routers.admin import clear_mfa


def main(usernames):
    if not usernames:
        sys.exit("usage: venv/bin/python -m tools.reset_mfa <username> [more ...]")
    db = SessionLocal()
    missing = [n for n in usernames if not db.query(User).filter_by(username=n).first()]
    if missing:
        sys.exit(f"No such user(s): {', '.join(missing)} - nothing was changed.")
    for name in usernames:
        u = db.query(User).filter_by(username=name).one()
        clear_mfa(db, u)
        audit(db, "user.reset_mfa", "SUCCESS", resource_type="user", resource_id=u.id,
              details={"via": "server_console"})
        print(f"{name}: two-factor authentication removed; it will be set up again at the next sign-in.")
    db.commit()
    db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
