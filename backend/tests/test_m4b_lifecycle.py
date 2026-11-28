"""HR lifecycle: employment history, onboarding / offboarding."""
from datetime import datetime

import pytest

from app import timeutil
from app.models import User

from .conftest import PW
from .test_encryption_payroll import _setup_employee


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now_local", lambda db: datetime(2026, 11, 2, 10, 0))


def test_history_records_hire_transfer_status_contracts(users, clock):
    emp = _setup_employee(users)
    d2 = users.admin.post("/departments", {"code": "MATH", "name": "Mathematics"}).json()["id"]
    users.hr.patch(f"/employees/{emp}", {"department_id": d2, "status": "ON_LEAVE", "phone": "1"})
    c = users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "PERMANENT", "start_date": "2026-01-01",
                                                      "position_title": "Lecturer"}).json()
    users.hr.patch(f"/contracts/{c['id']}", {"status": "ENDED", "end_date": "2026-10-31"})
    h = users.hr.get(f"/employees/{emp}/history").json()
    types = {e["event_type"]: e for e in h}
    assert set(types) == {"HIRED", "DEPARTMENT_CHANGE", "STATUS_CHANGE", "CONTRACT_START", "CONTRACT_END"}
    assert types["DEPARTMENT_CHANGE"]["details"] == {"from": "CSE001", "to": "MATH"}
    assert types["STATUS_CHANGE"]["details"] == {"from": "ACTIVE", "to": "ON_LEAVE"}
    assert types["CONTRACT_START"]["effective_date"] == "2026-01-01" and types["HIRED"]["by"] == "hr1"
    assert "phone" not in str(h)  # personal data never enters the history


def test_status_terminated_only_via_offboarding(users, clock):
    emp = _setup_employee(users)
    assert users.hr.patch(f"/employees/{emp}", {"status": "TERMINATED"}).status_code == 409


def test_onboarding_checklist(users, clock):
    emp = _setup_employee(users)
    r = users.hr.post(f"/employees/{emp}/onboarding")
    assert r.status_code == 201 and r.json()["ONBOARDING"]["total"] == 5
    assert users.hr.post(f"/employees/{emp}/onboarding").status_code == 409
    extra = users.hr.post(f"/employees/{emp}/lifecycle-tasks", {"process": "ONBOARDING", "title": "Library card"}).json()
    tasks = users.hr.get(f"/employees/{emp}/lifecycle").json()["ONBOARDING"]["tasks"]
    assert len(tasks) == 6 and tasks[-1]["id"] == extra["id"]
    for t in tasks:
        r = users.hr.post(f"/lifecycle-tasks/{t['id']}", {"done": True})
        assert r.json()["done"] and r.json()["done_by"] == "hr1"
    lc = users.hr.get(f"/employees/{emp}/lifecycle").json()["ONBOARDING"]
    assert lc["done"] == lc["total"] == 6
    assert any(e["event_type"] == "ONBOARDING_COMPLETED" for e in users.hr.get(f"/employees/{emp}/history").json())
    assert users.hr.post(f"/lifecycle-tasks/{tasks[0]['id']}", {"done": False}).json()["done"] is False
    assert users.fin.post(f"/employees/{emp}/onboarding").status_code == 403


def test_offboarding_is_complete_and_atomic(users, clock):
    emp = _setup_employee(users)
    users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "PERMANENT", "start_date": "2026-01-01"})
    lt = {t["code"]: t["id"] for t in users.hr.get("/leave/types").json()}
    users.hr.post("/leave/requests", {"employee_id": emp, "leave_type_id": lt["ANNUAL"],
                                      "start_date": "2026-12-14", "end_date": "2026-12-15"})
    # a portal account linked to this employee
    users.admin.post("/users", {"username": "ada", "password": PW, "role": "HR_OFFICER"})
    db = users.db()
    u = db.query(User).filter_by(username="ada").one()
    u.employee_id = emp
    db.commit()
    db.close()
    assert users.hr.post(f"/employees/{emp}/offboard", {"last_working_day": "2026-11-30", "reason": "x"}).status_code == 422
    r = users.hr.post(f"/employees/{emp}/offboard", {"last_working_day": "2026-11-30", "reason": "resigned"})
    assert r.status_code == 200
    assert r.json() == {"status": "TERMINATED", "contracts_ended": 1, "leave_cancelled": 1, "accounts_deactivated": 1}
    c = users.hr.get(f"/employees/{emp}/contracts").json()[0]
    assert (c["status"], c["end_date"]) == ("ENDED", "2026-11-30")
    assert users.hr.get(f"/leave/requests?employee_id={emp}").json()["items"][0]["status"] == "CANCELLED"
    assert [x for x in users.admin.get("/users").json() if x["username"] == "ada"][0]["is_active"] is False
    assert users.hr.get(f"/employees/{emp}/lifecycle").json()["OFFBOARDING"]["total"] == 5
    assert users.hr.post(f"/employees/{emp}/offboard", {"last_working_day": "2026-11-30", "reason": "again"}).status_code == 409
    ev = [e for e in users.hr.get(f"/employees/{emp}/history").json() if e["event_type"] == "OFFBOARDED"][0]
    assert ev["effective_date"] == "2026-11-30" and ev["details"]["reason"] == "resigned"
