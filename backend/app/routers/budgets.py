"""Department payroll budgets and utilization alerts.

spent      = gross payroll of APPROVED + PROCESSED runs of the year, by department snapshot (see reports)
projected  = spent + gross of runs still awaiting approval (CALCULATED)
status     = OVER if spent > budget, WARNING if spent >= threshold % of budget, else OK
"""
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import Department, DepartmentBudget, PayrollRecord, PayrollRun

router = APIRouter(tags=["budgets"])


class BudgetIn(BaseModel):
    department_id: int
    year: int = Field(ge=2000, le=2100)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    alert_threshold_pct: int = Field(default=80, ge=1, le=100)
    note: str | None = Field(default=None, max_length=200)


def gross_by_department(db, year, statuses):
    acc = defaultdict(lambda: Decimal("0"))
    rows = (db.query(PayrollRecord).join(PayrollRun, PayrollRecord.run_id == PayrollRun.id)
            .filter(PayrollRun.status.in_(statuses), PayrollRun.period_label.like(f"{year:04d}-%")))
    for r in rows:
        acc[r.department_id] += r.gross
    return acc


def status_of(spent, budget, threshold):
    if budget is None:
        return "NO_BUDGET"
    if spent > budget:
        return "OVER"
    if spent * 100 >= budget * threshold:
        return "WARNING"
    return "OK"


def utilization(db, year):
    spent = gross_by_department(db, year, ("APPROVED", "PROCESSED"))
    pending = gross_by_department(db, year, ("CALCULATED",))
    budgets = {b.department_id: b for b in db.query(DepartmentBudget).filter_by(year=year)}
    out = []
    for d in db.query(Department).order_by(Department.code):
        b = budgets.get(d.id)
        s, p = spent.get(d.id, Decimal("0")), pending.get(d.id, Decimal("0"))
        if b is None and s == 0 and p == 0 and not d.is_active:
            continue
        amount = Decimal(b.amount) if b else None
        thr = b.alert_threshold_pct if b else None
        out.append({"department_id": d.id, "department": f"{d.code} – {d.name}", "year": year,
                    "budget": f"{amount:.2f}" if amount is not None else None, "alert_threshold_pct": thr,
                    "spent": f"{s:.2f}", "pending": f"{p:.2f}", "projected": f"{s + p:.2f}",
                    "remaining": f"{amount - s:.2f}" if amount is not None else None,
                    "utilization_pct": f"{s / amount * 100:.1f}" if amount else None,
                    "projected_pct": f"{(s + p) / amount * 100:.1f}" if amount else None,
                    "status": status_of(s, amount, thr), "projected_status": status_of(s + p, amount, thr),
                    "note": b.note if b else None})
    return out


def warnings_for_run(db, run) -> list[dict]:
    """Departments in this run whose budget would reach its threshold once the run counts as spent."""
    y = int(run.period_label[:4])
    rows = {r["department_id"]: r for r in utilization(db, y)}
    depts = {r.department_id for r in db.query(PayrollRecord.department_id).filter_by(run_id=run.id)}
    return [{"department": rows[d]["department"], "status": rows[d]["status"], "utilization_pct": rows[d]["utilization_pct"]}
            for d in depts if d in rows and rows[d]["status"] in ("WARNING", "OVER")]


@router.get("/budgets")
def list_budgets(year: int | None = None, actor=Depends(require_permission("budget:read")), db: Session = Depends(get_db)):
    y = year or timeutil.now_local(db).year
    if not 2000 <= y <= 2100:
        raise HTTPException(422, "year out of range")
    return utilization(db, y)


@router.get("/budgets/alerts")
def budget_alerts(year: int | None = None, actor=Depends(require_permission("budget:read")), db: Session = Depends(get_db)):
    y = year or timeutil.now_local(db).year
    return [r for r in utilization(db, y) if r["status"] in ("WARNING", "OVER") or r["projected_status"] in ("WARNING", "OVER")]


@router.put("/budgets")
def set_budget(body: BudgetIn, request: Request, actor=Depends(require_permission("budget:manage")),
               db: Session = Depends(get_db)):
    if db.get(Department, body.department_id) is None:
        raise HTTPException(404, "Department not found")
    b = db.query(DepartmentBudget).filter_by(department_id=body.department_id, year=body.year).first()
    created = b is None
    if created:
        b = DepartmentBudget(department_id=body.department_id, year=body.year, amount=body.amount)
        db.add(b)
    b.amount, b.alert_threshold_pct, b.note, b.updated_by = body.amount, body.alert_threshold_pct, body.note, actor.id
    audit(db, "budget.create" if created else "budget.update", "SUCCESS", user=actor, request=request,
          resource_type="department", resource_id=body.department_id,
          details={"year": body.year, "threshold": body.alert_threshold_pct}, signed=True)
    db.commit()
    return [r for r in utilization(db, body.year) if r["department_id"] == body.department_id][0]
