"""Module 8: employee self-service portal - own data only."""
from datetime import datetime

import pytest

from app import timeutil

from .conftest import PW, add_rate, make_employee_user
from .test_encryption_payroll import RUN, _payroll_ready, _setup_employee


@pytest.fixture()
def clock(monkeypatch):
    t = {"now": datetime(2026, 12, 1, 8, 58)}
    monkeypatch.setattr(timeutil, "now_local", lambda db: t["now"])
    return t


@pytest.fixture()
def two(users):
    """Ada (with a processed Nov run + a draft Dec run) and Bob, each with a portal account."""
    a = _payroll_ready(users)
    b = _setup_employee(users, "E002", "NID-0002")
    add_rate(users, b, "3000", "2026-01-01")
    users.hr.post(f"/employees/{a}/contracts", {"contract_type": "PERMANENT", "position_title": "Lecturer", "start_date": "2026-01-01"})
    nov = users.fin.post("/payroll/runs", RUN).json()
    users.fin2.post(f"/payroll/runs/{nov['id']}/approve", {})
    users.fin.post(f"/payroll/runs/{nov['id']}/process")
    dec = users.fin.post("/payroll/runs", {"period_label": "2026-12", "start_date": "2026-12-01", "end_date": "2026-12-31",
                                           "idempotency_key": "dec-draft-1"}).json()
    ada, bob = make_employee_user(users, a, "ada"), make_employee_user(users, b, "bob")
    return {"a": a, "b": b, "ada": ada, "bob": bob, "nov": nov, "dec": dec}


def test_account_linking_rules(users):
    e = _setup_employee(users)
    num = users.hr.get(f"/employees/{e}").json()["employee_number"]
    base = {"password": PW, "role": "EMPLOYEE"}
    assert users.admin.post("/users", {**base, "username": "user1"}).status_code == 422  # number required
    assert users.admin.post("/users", {**base, "username": "user2", "employee_number": "NOPE"}).status_code == 422
    assert users.admin.post("/users", {**base, "username": "user3", "employee_number": num}).status_code == 201
    assert users.admin.post("/users", {**base, "username": "user4", "employee_number": num}).status_code == 409  # one per employee
    assert users.admin.post("/users", {"password": PW, "role": "HR_OFFICER", "username": "user5", "employee_number": num}).status_code == 422
    uid = [u for u in users.admin.get("/users").json() if u["username"] == "user3"][0]["id"]
    assert users.admin.patch(f"/users/{uid}", {"role": "FINANCE_OFFICER"}).status_code == 409


def test_profile_contract_salary_are_own(users, two):
    p = two["ada"].get("/self/profile").json()
    assert p["employee_number"] == "E001" and p["national_id"] == "NID-12345678"  # own personal data
    assert p["bank_account_masked"] == "•••• 7766" and "bank_account" not in p
    assert two["bob"].get("/self/profile").json()["employee_number"] == "E002"
    assert two["ada"].get("/self/contracts").json()[0]["position_title"] == "Lecturer"
    assert two["ada"].get("/self/salary").json()["current"]["amount"] == "5000.00"


def test_pending_salary_change_is_not_shown(users, two):
    users.fin.post(f"/employees/{two['a']}/salary-rates", {"amount": "9999", "effective_from": "2026-12-01"})
    s = two["ada"].get("/self/salary").json()
    assert [h["amount"] for h in s["history"]] == ["5000.00"]


def test_payslips_only_processed_and_own(users, two):
    ada, bob = two["ada"], two["bob"]
    lst = ada.get("/self/payslips").json()
    assert [x["period_label"] for x in lst] == ["2026-11"] and lst[0]["net"] == "5150.25"  # Dec draft hidden
    assert ada.get(f"/self/payslips/{two['nov']['id']}").json()["employee"]["employee_number"] == "E001"
    assert ada.get(f"/self/payslips/{two['dec']['id']}").status_code == 404  # draft
    assert bob.get(f"/self/payslips/{two['nov']['id']}").json()["net"] == "3000.00"  # Bob's own, not Ada's
    r = ada.get(f"/self/payslips/{two['nov']['id']}/pdf")
    assert r.status_code == 200 and r.content[:5] == b"%PDF-"


def test_employee_cannot_reach_staff_endpoints(users, two):
    ada = two["ada"]
    for path in ("/employees", f"/employees/{two['b']}", "/payroll/runs", f"/payroll/runs/{two['nov']['id']}/payslips/{two['b']}",
                 "/attendance", "/leave/requests", "/users", "/audit-logs", "/reports/dashboard", "/payments", "/budgets"):
        assert ada.get(path).status_code == 403, path
    assert ada.post("/leave/requests", {"employee_id": two["b"], "leave_type_id": 1, "start_date": "2026-12-14",
                                        "end_date": "2026-12-14"}).status_code == 403


def test_self_leave_request_ignores_foreign_employee_id(users, two, clock):
    ada, bob = two["ada"], two["bob"]
    t = {x["code"]: x["id"] for x in ada.get("/self/leave/types").json()}
    r = ada.post("/self/leave/requests", {"employee_id": two["b"], "leave_type_id": t["ANNUAL"],
                                          "start_date": "2026-12-14", "end_date": "2026-12-15", "reason": "trip"})
    assert r.status_code == 201 and r.json()["employee_id"] == two["a"]  # forced to Ada
    assert ada.get("/self/leave/balances?year=2026").json()[0]["pending"] == "2.0"
    assert bob.get("/self/leave/requests").json() == []
    rid = r.json()["id"]
    assert bob.post(f"/self/leave/requests/{rid}/cancel").status_code == 404  # not Bob's
    assert users.hr.post(f"/leave/requests/{rid}/approve", {}).status_code == 200  # HR decides
    h = ada.get("/self/leave/requests").json()[0]
    assert h["status"] == "APPROVED"


def test_self_clock_in_out_and_setting(users, two, clock):
    ada = two["ada"]
    r = ada.post("/self/attendance/clock-in")
    assert r.status_code == 201 and r.json()["employee_id"] == two["a"] and r.json()["status"] == "PRESENT"
    assert ada.post("/self/attendance/clock-in").status_code == 409
    clock["now"] = datetime(2026, 12, 1, 17, 30)
    assert ada.post("/self/attendance/clock-out").json()["worked_hours"] == 8.53
    a = ada.get("/self/attendance").json()
    assert a["total"] == 1 and a["today"]["clock_out"] == "17:30" and a["self_clock_enabled"] is True
    users.admin.put("/settings/attendance.self_clock", {"value": "false"})
    assert two["bob"].post("/self/attendance/clock-in").status_code == 403


def test_unlinked_account_and_offboarding(users, two):
    assert users.hr.get("/self/profile").status_code == 403  # staff role lacks self:read
    r = users.hr.post(f"/employees/{two['b']}/offboard", {"last_working_day": "2026-12-31", "reason": "contract end"})
    assert r.json()["accounts_deactivated"] == 1
    assert two["bob"].get("/self/profile").status_code == 401  # session and key revoked
