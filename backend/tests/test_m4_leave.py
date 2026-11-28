"""Module 4: leave types, balances, requests, approvals, attendance link."""
from datetime import datetime

import pytest

from app import timeutil

from .conftest import PW
from .test_encryption_payroll import _setup_employee


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now_local", lambda db: datetime(2026, 11, 2, 10, 0))  # Monday


def _types(u):
    return {t["code"]: t["id"] for t in u.hr.get("/leave/types").json()}


def _hr2(users):
    users.admin.post("/users", {"username": "hr2", "password": PW, "role": "HR_OFFICER"})
    users.clock.advance()
    return users.make("hr2")


def _req(u, emp, t, start, end, who=None, **kw):
    return (who or u.hr).post("/leave/requests", {"employee_id": emp, "leave_type_id": t, "start_date": start,
                                                  "end_date": end, **kw})


def test_default_types_and_balance(users, clock):
    emp = _setup_employee(users)
    t = _types(users)
    assert set(t) == {"ANNUAL", "SICK", "UNPAID"}
    b = {x["code"]: x for x in users.hr.get(f"/leave/balances?employee_id={emp}&year=2026").json()}
    assert b["ANNUAL"]["entitlement"] == "20.0" and b["ANNUAL"]["available"] == "20.0"
    assert b["UNPAID"]["available"] is None  # unlimited


def test_request_counts_weekdays_and_reduces_balance(users, clock):
    emp = _setup_employee(users)
    t = _types(users)
    r = _req(users, emp, t["ANNUAL"], "2026-11-06", "2026-11-11", reason="family")  # Fri..Wed = 4 weekdays
    assert r.status_code == 201 and r.json()["days"] == "4.0" and r.json()["status"] == "PENDING"
    b = {x["code"]: x for x in users.hr.get(f"/leave/balances?employee_id={emp}&year=2026").json()}
    assert (b["ANNUAL"]["pending"], b["ANNUAL"]["available"]) == ("4.0", "16.0")


def test_validation_and_overlap(users, clock):
    emp = _setup_employee(users)
    t = _types(users)
    assert _req(users, emp, t["ANNUAL"], "2026-11-10", "2026-11-09").status_code == 422
    assert _req(users, emp, t["ANNUAL"], "2026-12-30", "2027-01-02").status_code == 422  # crosses year
    assert _req(users, emp, t["ANNUAL"], "2026-11-07", "2026-11-08").status_code == 422  # weekend only
    assert _req(users, emp, 999, "2026-11-10", "2026-11-11").status_code == 422
    assert _req(users, emp, t["SICK"], "2026-11-02", "2026-11-30").status_code == 422  # 21 days > 10
    assert _req(users, emp, t["ANNUAL"], "2026-11-10", "2026-11-12").status_code == 201
    r = _req(users, emp, t["SICK"], "2026-11-12", "2026-11-13")
    assert r.status_code == 409 and "Overlaps" in r.json()["detail"]


def test_approval_rules_and_attendance(users, clock):
    hr2 = _hr2(users)
    emp = _setup_employee(users)
    t = _types(users)
    rid = _req(users, emp, t["ANNUAL"], "2026-11-16", "2026-11-17").json()["id"]
    assert users.hr.post(f"/leave/requests/{rid}/approve", {}).status_code == 403  # requester
    assert users.fin.post(f"/leave/requests/{rid}/approve", {}).status_code == 403  # no permission
    r = hr2.post(f"/leave/requests/{rid}/approve", {"comment": "enjoy"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    assert hr2.post(f"/leave/requests/{rid}/approve", {}).status_code == 409
    att = users.hr.get(f"/attendance?employee_id={emp}").json()
    assert {(a["work_date"], a["status"]) for a in att["items"]} == {("2026-11-16", "ON_LEAVE"), ("2026-11-17", "ON_LEAVE")}
    b = {x["code"]: x for x in users.hr.get(f"/leave/balances?employee_id={emp}&year=2026").json()}
    assert (b["ANNUAL"]["used"], b["ANNUAL"]["available"]) == ("2.0", "18.0")
    h = users.hr.get(f"/leave/requests/{rid}/history").json()
    assert [(e["action"], e["actor"]) for e in h] == [("CREATED", "hr1"), ("APPROVED", "hr2")]


def test_mark_absences_respects_approved_leave(users, clock, monkeypatch):
    hr2 = _hr2(users)
    emp = _setup_employee(users)
    rid = _req(users, emp, _types(users)["ANNUAL"], "2026-11-02", "2026-11-02").json()["id"]
    users.hr.post("/attendance/mark-absences", {"work_date": "2026-11-02"})  # before approval -> ABSENT
    hr2.post(f"/leave/requests/{rid}/approve", {})  # converts the absence into ON_LEAVE
    att = users.hr.get(f"/attendance?employee_id={emp}").json()["items"]
    assert [a["status"] for a in att] == ["ON_LEAVE"]


def test_reject_and_cancel(users, clock):
    hr2 = _hr2(users)
    emp = _setup_employee(users)
    t = _types(users)
    a = _req(users, emp, t["ANNUAL"], "2026-11-16", "2026-11-16").json()["id"]
    assert hr2.post(f"/leave/requests/{a}/reject", {"comment": ""}).status_code == 422
    assert hr2.post(f"/leave/requests/{a}/reject", {"comment": "exam week"}).json()["status"] == "REJECTED"
    b = _req(users, emp, t["ANNUAL"], "2026-11-16", "2026-11-16").json()["id"]  # free again after rejection
    hr2.post(f"/leave/requests/{b}/approve", {})
    assert users.hr.post(f"/leave/requests/{b}/cancel", {}).json()["status"] == "CANCELLED"  # future -> allowed
    assert users.hr.get(f"/attendance?employee_id={emp}").json()["total"] == 0  # ON_LEAVE rows removed
    c = _req(users, emp, t["ANNUAL"], "2026-11-02", "2026-11-02").json()["id"]  # today
    hr2.post(f"/leave/requests/{c}/approve", {})
    assert users.hr.post(f"/leave/requests/{c}/cancel", {}).status_code == 409  # already started


def test_allocation_override_and_recheck_on_approval(users, clock):
    hr2 = _hr2(users)
    emp = _setup_employee(users)
    t = _types(users)
    users.hr.put("/leave/allocations", {"employee_id": emp, "leave_type_id": t["SICK"], "year": 2026, "days": 3})
    r1 = _req(users, emp, t["SICK"], "2026-11-16", "2026-11-17").json()["id"]
    assert _req(users, emp, t["SICK"], "2026-11-18", "2026-11-19").status_code == 422  # 2 pending + 2 > 3
    users.hr.put("/leave/allocations", {"employee_id": emp, "leave_type_id": t["SICK"], "year": 2026, "days": 1})
    r = hr2.post(f"/leave/requests/{r1}/approve", {})
    assert r.status_code == 409 and "no longer sufficient" in r.json()["detail"]


def test_leave_types_managed_by_hr_only(users, clock):
    r = users.hr.post("/leave/types", {"code": "STUDY", "name": "Study leave", "annual_days": 5})
    assert r.status_code == 201
    assert users.hr.post("/leave/types", {"code": "STUDY", "name": "Dup", "annual_days": 5}).status_code == 409
    assert users.hr.post("/leave/types", {"code": "bad code", "name": "Bad", "annual_days": 5}).status_code == 422
    assert users.fin.post("/leave/types", {"code": "X1", "name": "Xx", "annual_days": 5}).status_code == 403
    tid = r.json()["id"]
    assert users.hr.patch(f"/leave/types/{tid}", {"is_active": False}).json()["is_active"] is False
    emp = _setup_employee(users)
    assert _req(users, emp, tid, "2026-11-16", "2026-11-16").status_code == 422  # inactive


def test_inbox_and_list(users, clock):
    hr2 = _hr2(users)
    emp = _setup_employee(users)
    rid = _req(users, emp, _types(users)["ANNUAL"], "2026-11-16", "2026-11-16").json()["id"]
    assert users.hr.get("/approvals/pending").json()["leave_requests"] == []  # own request hidden
    assert [x["id"] for x in hr2.get("/approvals/pending").json()["leave_requests"]] == [rid]
    lst = users.hr.get("/leave/requests?status=PENDING").json()
    assert lst["total"] == 1 and lst["items"][0]["leave_type"] == "Annual leave"
    assert users.admin.get("/leave/requests").status_code == 403
