import secrets

from .models import LeaveType, Permission, Role, User
from .permissions import ALL_PERMISSIONS, ROLE_PERMISSIONS
from .security import hash_password


def seed_roles(db):
    perms = {}
    for code in ALL_PERMISSIONS:
        p = db.query(Permission).filter_by(code=code).first() or Permission(code=code)
        db.add(p)
        perms[code] = p
    db.flush()
    for name, codes in ROLE_PERMISSIONS.items():
        role = db.query(Role).filter_by(name=name).first()
        if role is None:
            role = Role(name=name)
            db.add(role)
            role.permissions = [perms[c] for c in codes]
    db.commit()


DEFAULT_LEAVE_TYPES = [("ANNUAL", "Annual leave", 20, True, True), ("SICK", "Sick leave", 10, True, True),
                       ("UNPAID", "Unpaid leave", 0, False, False)]


def seed_leave_types(db):
    """Same defaults as migration 0005 (used for databases built without migrations, e.g. tests)."""
    if db.query(LeaveType).count() == 0:
        for code, name, days, bal, paid in DEFAULT_LEAVE_TYPES:
            db.add(LeaveType(code=code, name=name, annual_days=days, requires_balance=bal, paid=paid, is_active=True))
        db.commit()


def create_user(db, username, password, role_name):
    role = db.query(Role).filter_by(name=role_name).one()
    u = User(username=username, password_hash=hash_password(password), role_id=role.id)
    db.add(u)
    db.commit()
    return u


DEFAULT_USERS = [("admin1", "ADMIN"), ("hr1", "HR_OFFICER"),
                 ("finance1", "FINANCE_OFFICER"), ("finance2", "FINANCE_OFFICER")]


def new_password() -> str:
    # random, and always contains upper, lower and digit so it passes the admin password policy
    return "Init-" + secrets.token_urlsafe(12) + "-9a"


def main():
    """Seeds roles/permissions and the four demo accounts. Safe to run again: existing users are kept.
    Run AFTER `alembic upgrade head`. Prints each NEW account's random initial password once."""
    from sqlalchemy import inspect

    from .db import SessionLocal, engine
    if "users" not in inspect(engine).get_table_names():
        raise SystemExit("Tables do not exist yet: run `alembic upgrade head` first.")
    db = SessionLocal()
    seed_roles(db)
    seed_leave_types(db)
    created = 0
    for username, role in DEFAULT_USERS:
        if db.query(User).filter_by(username=username).first():
            print(f"exists  {username} ({role}) - unchanged")
            continue
        pw = new_password()
        create_user(db, username, pw, role)
        created += 1
        print(f"created {username:9} ({role:15}) initial password: {pw}")
    if created:
        print("Write these passwords down now; they are not stored anywhere in plain text.")
    db.close()


if __name__ == "__main__":
    main()
