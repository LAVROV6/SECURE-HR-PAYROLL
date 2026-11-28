"""Module 5: payroll analytics and PDF / Excel reports."""
import io
from datetime import datetime

import pytest
from openpyxl import load_workbook

from app import timeutil
from app.models import AuditLog

from .test_encryption_payroll import _payroll_ready, _setup_employee
from .conftest import add_rate


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now_local", lambda db: datetime(2026, 12, 15, 10, 0))


def _final_run(u, period, process=True):
    y, m = period.split("-")
    end = {"02": "28"}.get(m, "30")
    run = u.fin.post("/payroll/runs", {"period_label": period, "start_date": f"{period}-01",
                                       "end_date": f"{period}-{end}", "idempotency_key": f"rep-{period}-x"}).json()
    if process:
        u.fin2.post(f"/payroll/runs/{run['id']}/approve", {})
        u.fin.post(f"/payroll/runs/{run['id']}/process")
    return run


@pytest.fixture()
def data(users):
    a = _payroll_ready(users)  # dept CSE001: 5000 basic, Nov: 5400.50 gross / 5150.25 net; Oct: +999 bonus
    b = _setup_employee(users, "E002", "NID-0002")  # dept CSE002
    add_rate(users, b, "3000", "2026-01-01")
    _final_run(users, "2026-10")
    _final_run(users, "2026-11")
    _final_run(users, "2026-12", process=False)  # draft: must be ignored
    return a, b


def test_monthly_report_counts_only_final_runs(users, clock, data):
    r = users.fin.get("/reports/payroll/monthly?year=2026").json()
    m = {x["period"]: x for x in r["rows"]}
    assert len(r["rows"]) == 12 and m["2026-01"]["employees"] == 0
    # Oct: ada 5000+300.50+999 = 6299.50 gross, net 6049.25; E002 3000
    assert (m["2026-10"]["gross"], m["2026-10"]["net"], m["2026-10"]["employees"]) == ("9299.50", "9049.25", 2)
    assert (m["2026-11"]["gross"], m["2026-11"]["net"]) == ("8400.50", "8150.25")
    assert m["2026-12"]["employees"] == 0  # draft run excluded
    assert r["totals"]["net"] == "17199.50" and r["totals"]["deductions"] == "500.50"


def test_department_report_uses_snapshot(users, clock, data):
    a, b = data
    d3 = users.admin.post("/departments", {"code": "NEW", "name": "New"}).json()["id"]
    users.hr.patch(f"/employees/{a}", {"department_id": d3})  # transfer AFTER the runs
    rows = {x["department"].split(" ")[0]: x for x in users.fin.get("/reports/payroll/departments?year=2026").json()["rows"]}
    assert set(rows) == {"CSE001", "CSE002"} and rows["CSE001"]["gross"] == "11700.00"
    assert rows["CSE001"]["employees"] == 1
    p = users.fin.get("/reports/payroll/departments?year=2026&period=2026-11").json()
    assert p["totals"]["net"] == "8150.25"


def test_annual_report_by_employee(users, clock, data):
    r = users.fin.get("/reports/payroll/annual?year=2026").json()
    rows = {x["employee"].split(" ")[0]: x for x in r["rows"]}
    assert rows["E001"]["months"] == 2 and rows["E001"]["net"] == "11199.50"
    assert rows["E002"]["net"] == "6000.00" and r["totals"]["net"] == "17199.50"


def test_excel_export_has_real_numbers(users, clock, data):
    resp = users.fin.get("/reports/payroll/monthly/xlsx?year=2026")
    assert resp.status_code == 200 and "spreadsheetml" in resp.headers["content-type"]
    assert 'payroll_monthly_2026.xlsx' in resp.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(resp.content)).active
    assert ws["A1"].value == "Monthly payroll report 2026"
    header = [c.value for c in ws[3]]
    assert header[:3] == ["Period", "Employees", "Basic"]
    rows = {r[0]: r for r in ws.iter_rows(min_row=4, values_only=True)}
    assert rows["2026-10"][header.index("Net")] == pytest.approx(9049.25)
    assert rows["Total 2026"][header.index("Net")] == pytest.approx(17199.50)


def test_pdf_exports_and_audit(users, clock, data):
    for path in ("monthly", "departments", "annual"):
        r = users.fin.get(f"/reports/payroll/{path}/pdf?year=2026")
        assert r.status_code == 200 and r.content[:5] == b"%PDF-", path
    assert users.fin.get("/reports/payroll/annual/docx?year=2026").status_code == 422
    db = users.db()
    assert db.query(AuditLog).filter_by(action="report.export").count() == 3
    db.close()


def test_dashboard_and_rbac(users, clock, data):
    d = users.fin.get("/reports/dashboard").json()
    assert d["active_employees"] == 2 and d["ytd_net"] == "17199.50"
    assert d["last_run"]["period"] == "2026-11" and d["runs_awaiting_approval"] == 1
    for who in (users.hr, users.admin):
        assert who.get("/reports/payroll/monthly").status_code == 403
        assert who.get("/reports/payroll/monthly/xlsx").status_code == 403
    assert users.fin.get("/reports/payroll/monthly?year=1900").status_code == 422
