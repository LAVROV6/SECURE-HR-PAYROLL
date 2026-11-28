"""Finance: salary rates, pay items (allowance / bonus / overtime / deduction) and payroll runs.

Payroll formula (per employee, per run), all amounts in the same currency, rounded to 0.01:

    basic       = monthly salary rate in force during the run period
    allowances  = sum of ALLOWANCE items (recurring, or labelled with the run's period)
    bonuses     = sum of BONUS items      (same rule)
    overtime    = sum of OVERTIME items   (same rule; each item = hours x hourly rate)
    gross       = basic + allowances + bonuses + overtime
    deductions  = sum of DEDUCTION items  (same rule)
    net         = gross - deductions

No tax, social-security or other statutory rule is applied automatically. Such rules are
country-specific and must come from verified sources; enter them as DEDUCTION items.
"""
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from .. import approvals, settings_store
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import Employee, PayItem, PayrollRecord, PayrollRecordItem, PayrollRun, SalaryRate, User

router = APIRouter(tags=["finance"])
CENT = Decimal("0.01")
PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"  # YYYY-MM
KINDS = ("ALLOWANCE", "BONUS", "OVERTIME", "DEDUCTION")


class RateIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    effective_from: date
    effective_to: date | None = None
    reason: str | None = Field(default=None, max_length=200)


class PayItemIn(BaseModel):
    kind: str = Field(pattern="^(ALLOWANCE|BONUS|OVERTIME|DEDUCTION)$")
    name: str = Field(min_length=1, max_length=100)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    hours: Decimal | None = Field(default=None, gt=0, le=744, max_digits=6, decimal_places=2)
    hourly_rate: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    period_label: str | None = Field(default=None, pattern=PERIOD)

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "OVERTIME":
            if self.hours is None or self.hourly_rate is None:
                raise ValueError("overtime needs hours and hourly_rate")
            self.amount = (self.hours * self.hourly_rate).quantize(CENT)
        else:
            if self.amount is None:
                raise ValueError("amount is required")
            if self.hours is not None or self.hourly_rate is not None:
                raise ValueError("hours / hourly_rate are only allowed for OVERTIME")
            self.amount = self.amount.quantize(CENT)
        return self


class DecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


class RejectIn(BaseModel):
    comment: str = Field(min_length=3, max_length=500)


class RunIn(BaseModel):
    period_label: str = Field(pattern=PERIOD)
    start_date: date
    end_date: date
    idempotency_key: str = Field(min_length=8, max_length=64)


def _employee_or_404(db, emp_id):
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "Employee not found")
    return e


def _run_or_404(db, run_id):
    run = db.get(PayrollRun, run_id)
    if run is None:
        raise HTTPException(404, "Payroll run not found")
    return run


# ---------------- salary rates ----------------
@router.post("/employees/{emp_id}/salary-rates", status_code=201)
def add_rate(emp_id: int, body: RateIn, request: Request,
             actor=Depends(require_permission("salary_rate:create")), db: Session = Depends(get_db)):
    _employee_or_404(db, emp_id)
    if body.effective_to and body.effective_to < body.effective_from:
        raise HTTPException(422, "effective_to is before effective_from")
    if (db.query(SalaryRate).filter(SalaryRate.employee_id == emp_id, SalaryRate.effective_from == body.effective_from,
                                    SalaryRate.status.in_(["ACTIVE", "PENDING"])).first()):
        raise HTTPException(409, "A salary rate (active or pending) already starts on that date")
    needs_approval = settings_store.get_bool(db, "salary.approval_required")
    r = SalaryRate(employee_id=emp_id, amount=body.amount.quantize(CENT), effective_from=body.effective_from,
                   effective_to=body.effective_to, reason=body.reason, changed_by=actor.id,
                   status="PENDING" if needs_approval else "ACTIVE")
    db.add(r)
    db.flush()
    if not needs_approval:
        _activate_rate(db, r)
    approvals.record(db, "salary_rate", r.id, "CREATED", actor, comment=body.reason)
    audit(db, "salary_rate.update", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=emp_id, details={"changed": ["amount", "effective_from"], "rate_id": r.id, "status": r.status},
          signed=True)
    db.commit()
    return {"id": r.id, "employee_id": emp_id, "status": r.status}


def _activate_rate(db, r):
    """Fit an approved rate into the employee's ACTIVE timeline so ranges never overlap."""
    others = (db.query(SalaryRate).filter(SalaryRate.employee_id == r.employee_id, SalaryRate.status == "ACTIVE",
                                          SalaryRate.id != r.id).order_by(SalaryRate.effective_from).all())
    day_before = date.fromordinal(r.effective_from.toordinal() - 1)
    for o in others:
        if o.effective_from < r.effective_from and (o.effective_to is None or o.effective_to >= r.effective_from):
            o.effective_to = day_before
    later = [o for o in others if o.effective_from > r.effective_from]
    if later and (r.effective_to is None or r.effective_to >= later[0].effective_from):
        r.effective_to = date.fromordinal(later[0].effective_from.toordinal() - 1)
    r.status = "ACTIVE"


def _rate_out(r, names=None):
    names = names or {}
    return {"id": r.id, "employee_id": r.employee_id, "amount": str(r.amount),
            "effective_from": r.effective_from.isoformat(),
            "effective_to": r.effective_to.isoformat() if r.effective_to else None, "reason": r.reason,
            "status": r.status, "requested_by": names.get(r.changed_by, r.changed_by),
            "approved_by": names.get(r.approved_by, r.approved_by)}


def _names(db, ids):
    ids = {i for i in ids if i}
    return {u.id: u.username for u in db.query(User).filter(User.id.in_(ids))} if ids else {}


@router.post("/salary-rates/{rate_id}/approve")
def approve_rate(rate_id: int, body: DecisionIn, request: Request,
                 actor=Depends(require_permission("salary_rate:approve")), db: Session = Depends(get_db)):
    r = db.get(SalaryRate, rate_id)
    if r is None:
        raise HTTPException(404, "Salary change not found")
    if r.changed_by == actor.id:
        audit(db, "salary_rate.approve", "DENIED", user=actor, request=request, resource_type="salary_rate",
              resource_id=r.id, failure_reason="requester cannot approve own change")
        db.commit()
        raise HTTPException(403, "You cannot approve a salary change you requested (separation of duties)")
    if r.status != "PENDING":
        raise HTTPException(409, f"Salary change is {r.status}, not pending")
    if (db.query(SalaryRate).filter(SalaryRate.employee_id == r.employee_id, SalaryRate.status == "ACTIVE",
                                    SalaryRate.effective_from == r.effective_from).first()):
        raise HTTPException(409, "An active rate already starts on that date")
    _activate_rate(db, r)
    r.approved_by, r.approved_at = actor.id, datetime.utcnow()
    approvals.record(db, "salary_rate", r.id, "APPROVED", actor, level=1, comment=body.comment)
    audit(db, "salary_rate.approve", "SUCCESS", user=actor, request=request, resource_type="salary_rate",
          resource_id=r.id, details={"employee_id": r.employee_id}, signed=True)
    db.commit()
    return _rate_out(r)


@router.post("/salary-rates/{rate_id}/reject")
def reject_rate(rate_id: int, body: RejectIn, request: Request,
                actor=Depends(require_permission("salary_rate:approve")), db: Session = Depends(get_db)):
    r = db.get(SalaryRate, rate_id)
    if r is None:
        raise HTTPException(404, "Salary change not found")
    if r.status != "PENDING":
        raise HTTPException(409, f"Salary change is {r.status}, not pending")
    if r.changed_by == actor.id:
        raise HTTPException(403, "Withdraw your own request instead of rejecting it")
    r.status, r.approved_by, r.approved_at = "REJECTED", actor.id, datetime.utcnow()
    approvals.record(db, "salary_rate", r.id, "REJECTED", actor, comment=body.comment)
    audit(db, "salary_rate.reject", "SUCCESS", user=actor, request=request, resource_type="salary_rate",
          resource_id=r.id, signed=True)
    db.commit()
    return _rate_out(r)


@router.get("/salary-rates/{rate_id}/history")
def rate_history(rate_id: int, actor=Depends(require_permission("salary_rate:read")), db: Session = Depends(get_db)):
    if db.get(SalaryRate, rate_id) is None:
        raise HTTPException(404, "Salary change not found")
    return approvals.history(db, "salary_rate", rate_id)


@router.get("/employees/{emp_id}/salary-rates")
def list_rates(emp_id: int, actor=Depends(require_permission("salary_rate:read")),
               db: Session = Depends(get_db)):
    _employee_or_404(db, emp_id)
    rows = db.query(SalaryRate).filter_by(employee_id=emp_id).order_by(SalaryRate.effective_from, SalaryRate.id).all()
    names = _names(db, [x for r in rows for x in (r.changed_by, r.approved_by)])
    return [_rate_out(r, names) for r in rows]


# ---------------- pay items ----------------
def _item_out(i):
    return {"id": i.id, "kind": i.kind, "name": i.name, "amount": str(i.amount),
            "hours": str(i.hours) if i.hours is not None else None,
            "hourly_rate": str(i.hourly_rate) if i.hourly_rate is not None else None,
            "period_label": i.period_label}


@router.post("/employees/{emp_id}/pay-items", status_code=201)
def add_pay_item(emp_id: int, body: PayItemIn, request: Request,
                 actor=Depends(require_permission("pay_item:create")), db: Session = Depends(get_db)):
    _employee_or_404(db, emp_id)
    it = PayItem(employee_id=emp_id, created_by=actor.id, **body.model_dump())
    db.add(it)
    db.flush()
    audit(db, f"{body.kind.lower()}.create", "SUCCESS", user=actor, request=request,
          resource_type="pay_item", resource_id=it.id, details={"employee_id": emp_id, "kind": body.kind},
          signed=True)
    db.commit()
    return _item_out(it)


@router.get("/employees/{emp_id}/pay-items")
def list_pay_items(emp_id: int, actor=Depends(require_permission("pay_item:read")),
                   db: Session = Depends(get_db)):
    _employee_or_404(db, emp_id)
    return [_item_out(i) for i in db.query(PayItem).filter_by(employee_id=emp_id).order_by(PayItem.id)]


@router.delete("/pay-items/{item_id}")
def delete_pay_item(item_id: int, request: Request, actor=Depends(require_permission("pay_item:delete")),
                    db: Session = Depends(get_db)):
    """Removes an input item. Payroll records already calculated keep their own copy of the amounts,
    so deleting an item never changes the history of past runs."""
    it = db.get(PayItem, item_id)
    if it is None:
        raise HTTPException(404, "Pay item not found")
    emp_id, kind = it.employee_id, it.kind
    db.delete(it)
    audit(db, f"{kind.lower()}.delete", "SUCCESS", user=actor, request=request, resource_type="pay_item",
          resource_id=item_id, details={"employee_id": emp_id, "kind": kind}, signed=True)
    db.commit()
    return {"ok": True}


# ---------------- payroll ----------------
def calculate_employee(db, emp, run):
    """Returns the breakdown dict for one employee, or None when no salary rate is in force."""
    rates = (db.query(SalaryRate).filter(SalaryRate.employee_id == emp.id, SalaryRate.status == "ACTIVE",
                                         SalaryRate.effective_from <= run.end_date)
             .order_by(SalaryRate.effective_from.desc()).all())
    rate = next((r for r in rates if r.effective_to is None or r.effective_to >= run.start_date), None)
    if rate is None:
        return None
    sums = {k: Decimal("0") for k in KINDS}
    lines = []
    for it in db.query(PayItem).filter_by(employee_id=emp.id).order_by(PayItem.id):
        if it.period_label in (None, run.period_label):
            sums[it.kind] += it.amount
            lines.append({"kind": it.kind, "name": it.name, "amount": it.amount,
                          "hours": it.hours, "hourly_rate": it.hourly_rate})
    basic = rate.amount.quantize(CENT)
    allowances, bonuses, overtime = (sums[k].quantize(CENT) for k in ("ALLOWANCE", "BONUS", "OVERTIME"))
    additions = allowances + bonuses + overtime
    gross = basic + additions
    deductions = sums["DEDUCTION"].quantize(CENT)
    return {"basic": basic, "allowances": allowances, "bonuses": bonuses, "overtime": overtime,
            "additions": additions, "gross": gross, "deductions": deductions, "net": gross - deductions,
            "_items": lines}


def _run_out(run, n_records=None, names=None):
    names = names or {}
    out = {"id": run.id, "period_label": run.period_label, "status": run.status,
           "approvals_done": run.approvals_done, "approvals_required": run.approvals_required,
           "created_by_name": names.get(run.created_by), "approved_by_name": names.get(run.approved_by),
           "start_date": run.start_date.isoformat(), "end_date": run.end_date.isoformat(),
           "created_by": run.created_by, "approved_by": run.approved_by,
           "created_at": run.created_at.isoformat() if run.created_at else None,
           "processed_at": run.processed_at.isoformat() if run.processed_at else None,
           "total_net": str(run.total_net) if run.total_net is not None else None}
    if n_records is not None:
        out["employees"] = n_records
    return out


def _record_out(r):
    return {"employee_id": r.employee_id, "basic": str(r.basic), "allowances": str(r.allowances),
            "bonuses": str(r.bonuses), "overtime": str(r.overtime), "additions": str(r.additions),
            "gross": str(r.gross), "deductions": str(r.deductions), "net": str(r.net)}


@router.post("/payroll/runs", status_code=201)
def create_run(body: RunIn, request: Request, actor=Depends(require_permission("payroll_run:create")),
               db: Session = Depends(get_db)):
    existing = db.query(PayrollRun).filter_by(idempotency_key=body.idempotency_key).first()
    if existing:
        return _run_out(existing)  # idempotent retry of the same submission
    if body.end_date < body.start_date:
        raise HTTPException(422, "end_date is before start_date")
    clash = (db.query(PayrollRun).filter(PayrollRun.period_label == body.period_label,
                                         PayrollRun.status.notin_(["CANCELLED", "REJECTED"])).first())
    if clash:
        raise HTTPException(409, f"Period {body.period_label} already has a run (#{clash.id}, {clash.status}); "
                                 "cancel it first if it must be recalculated")
    try:  # one transaction: the run and every record, or nothing
        run = PayrollRun(period_label=body.period_label, start_date=body.start_date,
                         end_date=body.end_date, status="CALCULATED",
                         idempotency_key=body.idempotency_key, created_by=actor.id,
                         approvals_required=settings_store.get_int(db, "payroll.approval_levels"))
        db.add(run)
        db.flush()
        total, n = Decimal("0"), 0
        for emp in db.query(Employee).filter_by(status="ACTIVE").order_by(Employee.id):
            calc = calculate_employee(db, emp, run)
            if calc is None:
                continue
            lines = calc.pop("_items", [])
            rec = PayrollRecord(run_id=run.id, employee_id=emp.id, department_id=emp.department_id, **calc)
            db.add(rec)
            db.flush()
            for ln in lines:
                db.add(PayrollRecordItem(record_id=rec.id, **ln))
            total += calc["net"]
            n += 1
        run.total_net = total.quantize(CENT)
        approvals.record(db, "payroll_run", run.id, "CREATED", actor, comment=f"{n} employees")
        audit(db, "payroll_run.create", "SUCCESS", user=actor, request=request,
              resource_type="payroll_run", resource_id=run.id, details={"employees": n}, signed=True)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _run_out(run, n)


@router.get("/payroll/runs")
def list_runs(actor=Depends(require_permission("payroll_run:read")), db: Session = Depends(get_db)):
    runs = db.query(PayrollRun).order_by(PayrollRun.id.desc()).all()
    names = _names(db, [x for r in runs for x in (r.created_by, r.approved_by)])
    out = []
    for r in runs:
        o = _run_out(r, names=names)
        o["approved_by_me"] = actor.id in approvals.approvers_so_far(db, "payroll_run", r.id) if r.status == "CALCULATED" else None
        if r.status == "PROCESSED":
            from ..models import Payment
            st = [p.status for p in db.query(Payment.status).filter_by(run_id=r.id)]
            o["payments"] = {"count": len(st), "paid": st.count("PAID"), "failed": st.count("FAILED")}
        out.append(o)
    return out


@router.get("/payroll/runs/{run_id}/history")
def run_history(run_id: int, actor=Depends(require_permission("payroll_run:read")), db: Session = Depends(get_db)):
    _run_or_404(db, run_id)
    return approvals.history(db, "payroll_run", run_id)


@router.get("/payroll/runs/{run_id}/records")
def run_records(run_id: int, actor=Depends(require_permission("payroll_run:read")),
                db: Session = Depends(get_db)):
    _run_or_404(db, run_id)
    return [_record_out(r) for r in
            db.query(PayrollRecord).filter_by(run_id=run_id).order_by(PayrollRecord.employee_id)]


@router.get("/employees/{emp_id}/payroll-records")
def employee_payroll_history(emp_id: int, actor=Depends(require_permission("payroll_run:read")),
                             db: Session = Depends(get_db)):
    _employee_or_404(db, emp_id)
    rows = (db.query(PayrollRecord, PayrollRun).join(PayrollRun, PayrollRecord.run_id == PayrollRun.id)
            .filter(PayrollRecord.employee_id == emp_id).order_by(PayrollRun.start_date.desc()))
    return [{**_record_out(rec), "run_id": run.id, "period_label": run.period_label, "status": run.status}
            for rec, run in rows]


@router.post("/payroll/runs/{run_id}/approve")
def approve_run(run_id: int, request: Request, body: DecisionIn | None = None,
                actor=Depends(require_permission("payroll_run:approve")), db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    if run.created_by == actor.id:
        audit(db, "payroll_run.approve", "DENIED", user=actor, request=request,
              resource_type="payroll_run", resource_id=run.id,
              failure_reason="creator cannot approve own run")
        db.commit()
        raise HTTPException(403, "Creator cannot approve their own run (separation of duties)")
    if run.status != "CALCULATED":
        raise HTTPException(409, "Run is not awaiting approval")
    if actor.id in approvals.approvers_so_far(db, "payroll_run", run.id):
        audit(db, "payroll_run.approve", "DENIED", user=actor, request=request, resource_type="payroll_run",
              resource_id=run.id, failure_reason="already approved at an earlier level")
        db.commit()
        raise HTTPException(403, "You already approved this run; the next level needs a different officer")
    run.approvals_done += 1
    level = run.approvals_done
    if run.approvals_done >= run.approvals_required:
        run.status = "APPROVED"
    run.approved_by, run.approved_at = actor.id, datetime.utcnow()
    approvals.record(db, "payroll_run", run.id, "APPROVED", actor, level=level, comment=body.comment if body else None)
    audit(db, "payroll_run.approve", "SUCCESS", user=actor, request=request, resource_type="payroll_run",
          resource_id=run.id, details={"level": level, "of": run.approvals_required}, signed=True)
    db.commit()
    out = _run_out(run)
    if run.status == "APPROVED":  # now counts as spent: tell the approver about budget thresholds reached
        from .budgets import warnings_for_run
        out["budget_warnings"] = warnings_for_run(db, run)
    return out


@router.post("/payroll/runs/{run_id}/reject")
def reject_run(run_id: int, body: RejectIn, request: Request,
               actor=Depends(require_permission("payroll_run:approve")), db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    if run.created_by == actor.id:
        raise HTTPException(403, "Cancel your own run instead of rejecting it")
    if run.status != "CALCULATED":
        raise HTTPException(409, "Only runs awaiting approval can be rejected")
    run.status = "REJECTED"
    approvals.record(db, "payroll_run", run.id, "REJECTED", actor, level=run.approvals_done + 1, comment=body.comment)
    audit(db, "payroll_run.reject", "SUCCESS", user=actor, request=request, resource_type="payroll_run",
          resource_id=run.id, signed=True)
    db.commit()
    return _run_out(run)


@router.post("/payroll/runs/{run_id}/process")
def process_run(run_id: int, request: Request, actor=Depends(require_permission("payroll_run:process")),
                db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    if run.status != "APPROVED":
        raise HTTPException(409, "Run must be approved first")
    run.status, run.processed_at = "PROCESSED", datetime.utcnow()
    from .payments import create_payments
    create_payments(db, run)  # same transaction: processed <=> payments exist
    approvals.record(db, "payroll_run", run.id, "PROCESSED", actor)
    audit(db, "payroll_run.process", "SUCCESS", user=actor, request=request,
          resource_type="payroll_run", resource_id=run.id, signed=True)
    db.commit()
    return _run_out(run)


@router.post("/payroll/runs/{run_id}/cancel")
def cancel_run(run_id: int, request: Request, actor=Depends(require_permission("payroll_run:cancel")),
               db: Session = Depends(get_db)):
    """A calculated (not yet approved) run can be cancelled, e.g. after correcting an input.
    Its records stay in the database for traceability; the period can then be recalculated."""
    run = _run_or_404(db, run_id)
    if run.status != "CALCULATED":
        raise HTTPException(409, "Only runs that are not yet approved can be cancelled")
    run.status = "CANCELLED"
    approvals.record(db, "payroll_run", run.id, "CANCELLED", actor)
    audit(db, "payroll_run.cancel", "SUCCESS", user=actor, request=request,
          resource_type="payroll_run", resource_id=run.id, signed=True)
    db.commit()
    return _run_out(run)
