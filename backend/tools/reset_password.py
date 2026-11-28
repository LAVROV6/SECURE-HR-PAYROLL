"""Server-console password reset, for when an initial password is lost (e.g. the seed output was cleared).
Run on the SERVER only, from backend/:
    venv/bin/python -m tools.reset_password admin1            # one account
    venv/bin/python -m tools.reset_password admin1 hr1 ...    # several accounts

For each account: sets a new random initial password (printed ONCE, never stored in plain text),
unlocks it (failed_count = 0), ends its sessions and revokes its signing keys - the same as the
admin "reset password" action in the web UI. Every reset is audit-logged.
"""
import sys
from datetime import UTC, datetime

from app.audit import audit
from app.db import SessionLocal
from app.models import RefreshToken, User, UserPublicKey
from app.seed import new_password
from app.security import hash_password


def main(usernames):
    if not usernames:
        sys.exit("usage: venv/bin/python -m tools.reset_password <username> [more ...]")
    db = SessionLocal()
    missing = [n for n in usernames if not db.query(User).filter_by(username=n).first()]
    if missing:
        sys.exit(f"No such user(s): {', '.join(missing)} - nothing was changed.")
    now = datetime.now(UTC).replace(tzinfo=None)  # naive UTC, like the rest of the app
    out = []
    for name in usernames:
        u = db.query(User).filter_by(username=name).one()
        pw = new_password()
        u.password_hash = hash_password(pw)
        u.failed_count, u.locked_until = 0, None
        for t in db.query(RefreshToken).filter_by(user_id=u.id, revoked_at=None):
            t.revoked_at = now
        for k in db.query(UserPublicKey).filter_by(user_id=u.id, revoked_at=None):
            k.revoked_at = now
        audit(db, "user.reset_password", "SUCCESS", resource_type="user", resource_id=u.id,
              details={"via": "server_console"})
        out.append((name, pw))
    db.commit()
    for name, pw in out:
        print(f"{name:9} new initial password: {pw}")
    print("Write these down now; they are not stored anywhere in plain text.")
    db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
