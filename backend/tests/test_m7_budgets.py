"""Module 7: department budgets, utilization and alerts."""
from datetime import datetime

import pytest

from app import timeutil

from .test_encryption_payroll import RUN, _payroll_ready


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now_local", lambda db: datetime(2026, 11, 20, 10, 0))


def _dept(users):
    return users.admin.get("/departments").json()[0]["id"]


def test_budget_crud_validation_and_rbac(users, clock):
    _payroll_ready(users)
    d = _dept(users)
    assert users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "0"}).status_code == 422
    assert users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "100", "alert_threshold_pct": 120}).status_code == 422
    assert users.fin.put("/budgets", {"department_id": 999, "year": 2026, "amount": "100"}).status_code == 404
    r = users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "60000", "alert_threshold_pct": 75})
    assert r.status_code == 200 and r.json()["budget"] == "60000.00" and r.json()["status"] == "OK"
    r = users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "65000"})  # update, not duplicate
    assert r.json()["budget"] == "65000.00"
    assert len([x for x in users.fin.get("/budgets?year=2026").json() if x["budget"]]) == 1
    for who in (users.hr, users.admin):
        assert who.get("/budgets").status_code == 403
        assert who.put("/budgets", {"department_id": d, "year": 2026, "amount": "1"}).status_code == 403


def test_utilization_pending_then_warning_on_approval(users, clock):
    _payroll_ready(users)  # one employee, Nov gross 5400.50
    d = _dept(users)
    users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "6000", "alert_threshold_pct": 80})
    run = users.fin.post("/payroll/runs", RUN).json()
    b = [x for x in users.fin.get("/budgets?year=2026").json() if x["department_id"] == d][0]
    assert (b["spent"], b["pending"], b["status"], b["projected_status"]) == ("0.00", "5400.50", "OK", "WARNING")
    assert users.fin.get("/budgets/alerts?year=2026").json()[0]["department_id"] == d  # projected alert
    a = users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).json()
    assert a["budget_warnings"] == [{"department": b["department"], "status": "WARNING", "utilization_pct": "90.0"}]
    b = [x for x in users.fin.get("/budgets?year=2026").json() if x["department_id"] == d][0]
    assert (b["spent"], b["remaining"], b["utilization_pct"]) == ("5400.50", "599.50", "90.0")


def test_over_budget(users, clock):
    _payroll_ready(users)
    d = _dept(users)
    users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "5000"})
    run = users.fin.post("/payroll/runs", RUN).json()
    a = users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).json()
    assert a["budget_warnings"][0]["status"] == "OVER"
    assert [x for x in users.fin.get("/budgets?year=2026").json() if x["department_id"] == d][0]["remaining"] == "-400.50"


def test_no_warning_below_threshold(users, clock):
    _payroll_ready(users)
    d = _dept(users)
    users.fin.put("/budgets", {"department_id": d, "year": 2026, "amount": "100000"})
    run = users.fin.post("/payroll/runs", RUN).json()
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).json()["budget_warnings"] == []
    assert users.fin.get("/budgets/alerts?year=2026").json() == []
