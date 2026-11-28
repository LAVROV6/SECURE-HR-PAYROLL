"""Creates the accounts used by the automated frontend tests (admin1, hr1, fin1, fin2) with ONE known
password taken from the TEST_PASSWORD environment variable.

Safety: refuses to run unless the database has no users yet, so it can never touch real accounts.
Usage (from backend/):  TEST_PASSWORD='...' DATABASE_URL=sqlite:///./test_e2e.db venv/bin/python -m tools.create_test_users
"""
import os
import sys

from app.db import SessionLocal
from app.models import User
from app.seed import create_user, seed_roles

pw = os.environ.get("TEST_PASSWORD", "")
if len(pw) < 12:
    sys.exit("Set TEST_PASSWORD (12+ characters).")
db = SessionLocal()
if db.query(User).count():
    sys.exit("Refusing: this database already has users. Use a fresh test database.")
seed_roles(db)
for name, role in [("admin1", "ADMIN"), ("hr1", "HR_OFFICER"), ("fin1", "FINANCE_OFFICER"),
                   ("fin2", "FINANCE_OFFICER")]:
    create_user(db, name, pw, role)
    print("created", name, role)
