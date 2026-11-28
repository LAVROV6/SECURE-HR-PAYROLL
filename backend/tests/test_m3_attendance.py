"""Module 3: attendance - clock in/out, late, overtime, corrections, absences, summary, RBAC."""
from datetime import datetime

import pytest

from app import timeutil
from app.models import AuditLog

from .test_encryption_payroll import _setup_employee


@pytest.fixture()
def clock(monkeypatch):
    t = {"now": datetime(2026, 11, 16, 9, 5)}  # a Monday
    monkeypatch.setattr(timeutil, "now_local", lambda db: t["now"])
    return t


def test_on_time_clock_in_and_out_with_overtime(users, clock):
    emp = _setup_employee(users)
    r = users.hr.post("/attendance/clock-in", {"employee_id": emp})
    assert r.status_code == 201 and r.json()["status"] == "PRESENT" and r.json()["minutes_late"] == 0  # within grace
    assert users.hr.post("/attendance/clock-in", {"employee_id": emp}).status_code == 409
    clock["now"] = datetime(2026, 11, 16, 19, 35)
    r = users.hr.post("/attendance/clock-out", {"employee_id": emp}).json()
    assert r["worked_hours"] == 10.5 and r["overtime_hours"] == 2.5
    assert users.hr.post("/attendance/clock-out", {"employee_id": emp}).status_code == 409


def test_late_arrival_after_grace(users, clock):
    emp = _setup_employee(users)
    clock["now"] = datetime(2026, 11, 16, 9, 25)
    r = users.hr.post("/attendance/clock-in", {"employee_id": emp}).json()
    assert r["status"] == "LATE" and r["minutes_late"] == 25


def test_rules_follow_settings(users, clock):
    users.admin.put("/settings/attendance.work_start", {"value": "08:30"})
    users.admin.put("/settings/attendance.late_grace_minutes", {"value": "0"})
    assert users.admin.put("/settings/attendance.work_start", {"value": "25:00"}).status_code == 422
    assert users.admin.put("/settings/attendance.timezone", {"value": "Mars/Base"}).status_code == 422
    emp = _setup_employee(users)
    r = users.hr.post("/attendance/clock-in", {"employee_id": emp}).json()  # 09:05
    assert r["status"] == "LATE" and r["minutes_late"] == 35


def test_clock_out_without_clock_in_and_inactive_employee(users, clock):
    emp = _setup_employee(users)
    assert users.hr.post("/attendance/clock-out", {"employee_id": emp}).status_code == 409
    users.hr.patch(f"/employees/{emp}", {"status": "SUSPENDED"})
    assert users.hr.post("/attendance/clock-in", {"employee_id": emp}).status_code == 409
    assert users.hr.post("/attendance/clock-in", {"employee_id": 9999}).status_code == 404


def test_manual_correction_validated_audited_and_historised(users, clock):
    emp = _setup_employee(users)
    base = {"employee_id": emp, "work_date": "2026-11-13", "clock_in": "09:00", "clock_out": "17:00"}
    assert users.hr.put("/attendance", base).status_code == 422  # note (reason) required
    assert users.hr.put("/attendance", {**base, "note": "forgot badge", "clock_out": "08:00"}).status_code == 422
    assert users.hr.put("/attendance", {**base, "note": "future", "work_date": "2026-12-01"}).status_code == 422
    assert users.hr.put("/attendance", {**base, "note": "bad", "clock_in": "9am"}).status_code == 422
    assert users.hr.put("/attendance", {**base, "status": "ABSENT", "note": "x times"}).status_code == 422
    r = users.hr.put("/attendance", {**base, "note": "forgot badge"})
    assert r.status_code == 200 and r.json()["worked_hours"] == 8.0 and r.json()["source"] == "MANUAL"
    rid = r.json()["id"]
    r = users.hr.put("/attendance", {**base, "clock_out": "18:30", "note": "stayed for exam"}).json()
    assert r["id"] == rid and r["overtime_hours"] == 1.5  # same row updated, never duplicated
    h = users.hr.get(f"/attendance/{rid}/history").json()
    assert [e["action"] for e in h] == ["CREATED", "MODIFIED"] and "clock_out" in h[1]["comment"]
    db = users.db()
    assert db.query(AuditLog).filter_by(action="attendance.correct").one().details == {"changed": ["clock_out"]}
    db.close()


def test_mark_absences_skips_existing_weekends_and_future(users, clock):
    a = _setup_employee(users, "E1", "NID-1111")
    b = _setup_employee(users, "E2", "NID-2222")
    users.hr.post("/attendance/clock-in", {"employee_id": a})
    assert users.hr.post("/attendance/mark-absences", {"work_date": "2026-11-16"}).json() == {"absent": 1, "on_leave": 0}
    assert users.hr.post("/attendance/mark-absences", {"work_date": "2026-11-16"}).json() == {"absent": 0, "on_leave": 0}
    assert users.hr.post("/attendance/mark-absences", {"work_date": "2026-11-15"}).status_code == 422  # Sunday
    assert users.hr.post("/attendance/mark-absences", {"work_date": "2026-11-20"}).status_code == 422  # future
    rows = users.hr.get(f"/attendance?employee_id={b}").json()
    assert rows["total"] == 1 and rows["items"][0]["status"] == "ABSENT"


def test_list_filters_pagination_and_summary(users, clock):
    emp = _setup_employee(users)
    for d, cin, cout in [("02", "09:00", "17:00"), ("03", "09:40", "18:40"), ("04", "08:55", "19:55")]:
        users.hr.put("/attendance", {"employee_id": emp, "work_date": f"2026-11-{d}", "clock_in": cin,
                                     "clock_out": cout, "note": "import"})
    users.hr.put("/attendance", {"employee_id": emp, "work_date": "2026-11-05", "status": "ABSENT", "note": "no show"})
    page = users.hr.get("/attendance?limit=2&offset=0").json()
    assert page["total"] == 4 and len(page["items"]) == 2 and page["items"][0]["work_date"] == "2026-11-05"
    assert users.hr.get("/attendance?status=LATE").json()["total"] == 1
    assert users.hr.get("/attendance?date_from=2026-11-04").json()["total"] == 2
    s = users.fin.get("/attendance/summary?period=2026-11").json()[0]  # Finance can read for overtime
    assert (s["present_days"], s["late_days"], s["late_minutes"], s["absent_days"]) == (3, 1, 40, 1)
    assert s["worked_hours"] == 28.0 and s["overtime_hours"] == 4.0  # 8 + 9 + 11 h; 0 + 1 + 3 h over 8
    assert users.hr.get("/attendance/summary?period=2026-13").status_code == 422


def test_attendance_rbac(users, clock):
    emp = _setup_employee(users)
    assert users.fin.post("/attendance/clock-in", {"employee_id": emp}).status_code == 403
    assert users.admin.get("/attendance").status_code == 403
    assert users.fin.put("/attendance", {"employee_id": emp, "work_date": "2026-11-13", "clock_in": "09:00",
                                         "note": "abc"}).status_code == 403
