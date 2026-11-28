"""Payroll analytics and reports (JSON for the dashboard charts; PDF / Excel exports).

Only runs with status APPROVED or PROCESSED are counted ("final" payroll); drafts, rejected and cancelled
runs never appear in reports. Department figures use the department snapshot stored in each payroll
record at calculation time, so later transfers do not rewrite history.
"""
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import exports, timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission, user_permissions
from ..models import Department, Employee, PayrollRecord, PayrollRun

router = APIRouter(tags=["reports"])
FINAL = ("APPROVED", "PROCESSED")
AMOUNTS = ("basic", "allowances", "bonuses", "overtime", "gross", "deductions", "net")
MONEY_COLS = [(k, k.title(), "money") for k in AMOUNTS]


def _records(db, year, period=None):
    q = (db.query(PayrollRecord, PayrollRun).join(PayrollRun, PayrollRecord.run_id == PayrollRun.id)
         .filter(PayrollRun.status.in_(FINAL), PayrollRun.period_label.like(f"{year:04d}-%")))
    if period:
        q = q.filter(PayrollRun.period_label == period)
    return q.all()


def _zero():
    return {k: Decimal("0.00") for k in AMOUNTS}


def _fmt(d):
    return {k: (f"{v:.2f}" if isinstance(v, Decimal) else v) for k, v in d.items()}


def monthly(db, year):
    acc = {f"{year:04d}-{m:02d}": {**_zero(), "employees": 0} for m in range(1, 13)}
    for rec, run in _records(db, year):
        a = acc[run.period_label]
        for k in AMOUNTS:
            a[k] += getattr(rec, k)
        a["employees"] += 1
    rows = [{"period": p, **_fmt(a)} for p, a in acc.items()]
    tot = _zero()
    for p, a in acc.items():
        for k in AMOUNTS:
            tot[k] += a[k]
    return rows, {"period": f"Total {year}", **_fmt(tot), "employees": ""}


def by_department(db, year, period=None):
    acc = defaultdict(lambda: {**_zero(), "employees": set()})
    for rec, _run in _records(db, year, period):
        a = acc[rec.department_id]
        for k in AMOUNTS:
            a[k] += getattr(rec, k)
        a["employees"].add(rec.employee_id)
    depts = {d.id: d for d in db.query(Department)}
    rows = []
    for did, a in acc.items():
        d = depts.get(did)
        rows.append({"department_id": did, "department": f"{d.code} – {d.name}" if d else "(unknown)",
                     **_fmt({k: a[k] for k in AMOUNTS}), "employees": len(a["employees"])})
    rows.sort(key=lambda r: Decimal(r["gross"]), reverse=True)
    tot = _zero()
    for r in rows:
        for k in AMOUNTS:
            tot[k] += Decimal(r[k])
    return rows, {"department": "Total", **_fmt(tot), "employees": sum(r["employees"] for r in rows)}


def by_employee(db, year):
    acc = defaultdict(lambda: {**_zero(), "months": 0})
    for rec, _run in _records(db, year):
        a = acc[rec.employee_id]
        for k in AMOUNTS:
            a[k] += getattr(rec, k)
        a["months"] += 1
    emps = {e.id: e for e in db.query(Employee).filter(Employee.id.in_(acc))} if acc else {}
    rows = [{"employee_id": eid, "employee": f"{emps[eid].employee_number} {emps[eid].first_name} {emps[eid].last_name}",
             **_fmt({k: a[k] for k in AMOUNTS}), "months": a["months"]} for eid, a in acc.items()]
    rows.sort(key=lambda r: r["employee"])
    tot = _zero()
    for r in rows:
        for k in AMOUNTS:
            tot[k] += Decimal(r[k])
    return rows, {"employee": "Total", **_fmt(tot), "months": ""}


def _year(db, year):
    y = year or timeutil.now_local(db).year
    if not 2000 <= y <= 2100:
        raise HTTPException(422, "year out of range")
    return y


def _export(db, request, actor, fmt, name, title, subtitle, cols, rows, tot):
    if fmt not in ("pdf", "xlsx"):
        raise HTTPException(422, "format must be pdf or xlsx")
    audit(db, "report.export", "SUCCESS", user=actor, request=request, resource_type="report", resource_id=name,
          details={"format": fmt})
    db.commit()
    return exports.respond(fmt, name, title, subtitle, cols, rows, tot)


@router.get("/reports/payroll/monthly")
def report_monthly(year: int | None = None, actor=Depends(require_permission("report:read")), db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = monthly(db, y)
    return {"year": y, "rows": rows, "totals": tot}


@router.get("/reports/payroll/monthly/{fmt}")
def export_monthly(fmt: str, request: Request, year: int | None = None, actor=Depends(require_permission("report:read")),
                   db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = monthly(db, y)
    cols = [("period", "Period", "text"), ("employees", "Employees", "int")] + MONEY_COLS
    return _export(db, request, actor, fmt, f"payroll_monthly_{y}", f"Monthly payroll report {y}",
                   "approved and processed runs", cols, rows, tot)


@router.get("/reports/payroll/departments")
def report_departments(year: int | None = None, period: str | None = None,
                       actor=Depends(require_permission("report:read")), db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = by_department(db, y, period)
    return {"year": y, "period": period, "rows": rows, "totals": tot}


@router.get("/reports/payroll/departments/{fmt}")
def export_departments(fmt: str, request: Request, year: int | None = None, period: str | None = None,
                       actor=Depends(require_permission("report:read")), db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = by_department(db, y, period)
    cols = [("department", "Department", "text"), ("employees", "Employees", "int")] + MONEY_COLS
    return _export(db, request, actor, fmt, f"payroll_departments_{period or y}",
                   f"Department payroll expenditure {period or y}", "approved and processed runs", cols, rows, tot)


@router.get("/reports/payroll/annual")
def report_annual(year: int | None = None, actor=Depends(require_permission("report:read")), db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = by_employee(db, y)
    return {"year": y, "rows": rows, "totals": tot}


@router.get("/reports/payroll/annual/{fmt}")
def export_annual(fmt: str, request: Request, year: int | None = None, actor=Depends(require_permission("report:read")),
                  db: Session = Depends(get_db)):
    y = _year(db, year)
    rows, tot = by_employee(db, y)
    cols = [("employee", "Employee", "text"), ("months", "Months", "int")] + MONEY_COLS
    return _export(db, request, actor, fmt, f"payroll_annual_{y}", f"Annual payroll by employee {y}",
                   "approved and processed runs", cols, rows, tot)


@router.get("/reports/dashboard")
def dashboard(actor=Depends(require_permission("report:read")), db: Session = Depends(get_db)):
    """Headline numbers for the Finance dashboard."""
    y = timeutil.now_local(db).year
    rows, tot = monthly(db, y)
    last = (db.query(PayrollRun).filter(PayrollRun.status.in_(FINAL)).order_by(PayrollRun.period_label.desc()).first())
    perms = user_permissions(actor)
    return {
        "year": y,
        "active_employees": db.query(Employee).filter_by(status="ACTIVE").count(),
        "ytd_gross": tot["gross"], "ytd_net": tot["net"], "ytd_deductions": tot["deductions"],
        "last_run": {"period": last.period_label, "status": last.status, "total_net": f"{last.total_net:.2f}"} if last else None,
        "runs_awaiting_approval": db.query(PayrollRun).filter_by(status="CALCULATED").count()
        if "payroll_run:read" in perms else None,
    }
