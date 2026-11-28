import base64
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["HR_SKIP_DOTENV"] = "1"  # tests never read the developer's .env
# Default: in-memory SQLite. Set TEST_DATABASE_URL (see .env.mysql-test written by deploy/setup_mysql.sh)
# to run the SAME suite against MySQL 8. Every test drops and recreates all tables, so the guard below
# makes sure this can only ever point at a database whose name ends in "_test".
_url = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
if not _url.startswith("sqlite") and not _url.split("?")[0].rsplit("/", 1)[-1].endswith("_test"):
    raise SystemExit(f"Refusing to run tests against a non-test database: {_url.split('@')[-1]}")
os.environ["DATABASE_URL"] = _url
os.environ["FIELD_MASTER_KEY"] = base64.b64encode(os.urandom(32)).decode()
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["SERVER_PRIVATE_KEY_PATH"] = os.path.join(_tmp, "server.pem")
os.environ["LOGIN_RATE_LIMIT_PER_MIN"] = "1000"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import rate_limit, security  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.seed import create_user, seed_leave_types, seed_roles  # noqa: E402
from tools.signed_client import SignedClient  # noqa: E402


class Clock:
    def __init__(self):
        import time
        self.t = time.time()

    def __call__(self):
        return self.t

    def advance(self, s=31):
        self.t += s


PW = "Correct-Horse-Battery-9"


@pytest.fixture()
def env(monkeypatch):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    rate_limit.reset()
    db = SessionLocal()
    seed_roles(db)
    seed_leave_types(db)
    for name, role in [("admin1", "ADMIN"), ("hr1", "HR_OFFICER"),
                       ("fin1", "FINANCE_OFFICER"), ("fin2", "FINANCE_OFFICER")]:
        create_user(db, name, PW, role)
    db.close()
    clock = Clock()
    monkeypatch.setattr(security, "now_ts", clock)
    client = TestClient(app)

    class Env:
        pass
    e = Env()
    e.http, e.clock = client, clock

    def make(name):
        c = SignedClient(client, clock=clock)
        c.full_login(name, PW)
        clock.advance()
        return c
    e.make = make
    e.db = SessionLocal
    return e


@pytest.fixture()
def users(env):
    env.admin, env.hr, env.fin, env.fin2 = (env.make(n) for n in ("admin1", "hr1", "fin1", "fin2"))
    return env


def add_rate(u, emp, amount, effective_from, reason=None):
    """Salary changes need a second Finance officer: fin1 requests, fin2 approves."""
    body = {"amount": amount, "effective_from": effective_from, **({"reason": reason} if reason else {})}
    r = u.fin.post(f"/employees/{emp}/salary-rates", body)
    assert r.status_code == 201, r.text
    a = u.fin2.post(f"/salary-rates/{r.json()['id']}/approve", {})
    assert a.status_code == 200, a.text
    return r.json()["id"]


def make_employee_user(u, emp_id, username="ada.portal"):
    """Admin creates an EMPLOYEE account linked to employee `emp_id`; returns its signed client."""
    number = u.hr.get(f"/employees/{emp_id}").json()["employee_number"]
    r = u.admin.post("/users", {"username": username, "password": PW, "role": "EMPLOYEE", "employee_number": number})
    assert r.status_code == 201, r.text
    u.clock.advance()
    return u.make(username)
