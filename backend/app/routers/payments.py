"""Payment tracking, references and bank reconciliation.

Life cycle: a payment is created (PENDING) for every payroll record when its run is PROCESSED.
Finance marks it PAID (with the bank's transaction reference) or FAILED (with a reason; it can be paid
again later). Reconciliation matches bank-statement lines to payments by reference and EXACT amount.
"""
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import exports
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import Employee, Payment, PayrollRecord, PayrollRun

router = APIRouter(tags=["payments"])
CENT = Decimal("0.01")


class PaidIn(BaseModel):
    bank_reference: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9._/-]+$")


class FailedIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class StatementLine(BaseModel):
    reference: str = Field(min_length=1, max_length=40)
    amount: Decimal = Field(max_digits=14, decimal_places=2)
    bank_reference: str | None = Field(default=None, max_length=60)


class ReconcileIn(BaseModel):
    lines: list[StatementLine] = Field(min_length=1, max_length=5000)


def reference_for(run, emp_id) -> str:
    return f"PAY-{run.period_label}-R{run.id:04d}-E{emp_id:05d}"


def create_payments(db, run):
    """Called inside the transaction that processes a run."""
    for rec in db.query(PayrollRecord).filter_by(run_id=run.id):
        db.add(Payment(run_id=run.id, record_id=rec.id, employee_id=rec.employee_id,
                       reference=reference_for(run, rec.employee_id), status="PENDING"))


def mask(acc):
    return ("•••• " + acc[-4:]) if acc else None


def out(p: Payment, emp: Employee | None = None):
    o = {"id": p.id, "run_id": p.run_id, "employee_id": p.employee_id, "reference": p.reference,
         "amount": f"{p.record.net:.2f}", "status": p.status, "bank_reference": p.bank_reference,
         "paid_at": p.paid_at.isoformat() if p.paid_at else None, "failure_reason": p.failure_reason,
         "reconciled": p.reconciled_at is not None,
         "reconciled_at": p.reconciled_at.isoformat() if p.reconciled_at else None}
    if emp is not None:
        o["employee"] = f"{emp.employee_number} {emp.first_name} {emp.last_name}"
        o["bank_account_masked"] = mask(emp.bank_account)
    return o


def summary(db, run_id):
    rows = db.query(Payment).filter_by(run_id=run_id).all()
    total = sum((p.record.net for p in rows), Decimal("0"))
    paid = sum((p.record.net for p in rows if p.status == "PAID"), Decimal("0"))
    return {"count": len(rows), "pending": sum(p.status == "PENDING" for p in rows),
            "paid": sum(p.status == "PAID" for p in rows), "failed": sum(p.status == "FAILED" for p in rows),
            "reconciled": sum(p.reconciled_at is not None for p in rows),
            "total": f"{total:.2f}", "paid_amount": f"{paid:.2f}", "outstanding": f"{total - paid:.2f}"}


def _payment(db, pid):
    p = db.get(Payment, pid)
    if p is None:
        raise HTTPException(404, "Payment not found")
    return p


@router.get("/payments")
def list_payments(run_id: int | None = None, status: str | None = None, q: str | None = None, limit: int = 50,
                  offset: int = 0, actor=Depends(require_permission("payment:read")), db: Session = Depends(get_db)):
    query = db.query(Payment, Employee).join(Employee, Payment.employee_id == Employee.id)
    if run_id:
        query = query.filter(Payment.run_id == run_id)
    if status:
        query = query.filter(Payment.status == status)
    if q:
        like = f"%{q.strip()[:40]}%"
        query = query.filter(Payment.reference.like(like) | Employee.employee_number.like(like) |
                             Employee.last_name.like(like) | Payment.bank_reference.like(like))
    total = query.count()
    rows = query.order_by(Payment.id.desc()).offset(max(offset, 0)).limit(min(max(limit, 1), 200)).all()
    return {"total": total, "items": [out(p, e) for p, e in rows]}


@router.get("/payroll/runs/{run_id}/payment-summary")
def run_payment_summary(run_id: int, actor=Depends(require_permission("payment:read")), db: Session = Depends(get_db)):
    if db.get(PayrollRun, run_id) is None:
        raise HTTPException(404, "Payroll run not found")
    return summary(db, run_id)


@router.post("/payments/{pid}/mark-paid")
def mark_paid(pid: int, body: PaidIn, request: Request, actor=Depends(require_permission("payment:manage")),
              db: Session = Depends(get_db)):
    p = _payment(db, pid)
    if p.status == "PAID":
        raise HTTPException(409, "Payment is already marked paid")
    p.status, p.bank_reference, p.paid_at, p.failure_reason, p.updated_by = "PAID", body.bank_reference, datetime.utcnow(), None, actor.id
    audit(db, "payment.paid", "SUCCESS", user=actor, request=request, resource_type="payment", resource_id=p.id,
          details={"reference": p.reference}, signed=True)
    db.commit()
    return out(p)


@router.post("/payments/{pid}/mark-failed")
def mark_failed(pid: int, body: FailedIn, request: Request, actor=Depends(require_permission("payment:manage")),
                db: Session = Depends(get_db)):
    p = _payment(db, pid)
    if p.reconciled_at is not None:
        raise HTTPException(409, "A reconciled payment cannot be marked failed")
    p.status, p.failure_reason, p.updated_by, p.paid_at = "FAILED", body.reason, actor.id, None
    audit(db, "payment.failed", "SUCCESS", user=actor, request=request, resource_type="payment", resource_id=p.id,
          details={"reference": p.reference}, signed=True)
    db.commit()
    return out(p)


@router.post("/payments/reconcile")
def reconcile(body: ReconcileIn, request: Request, actor=Depends(require_permission("payment:manage")),
              db: Session = Depends(get_db)):
    """Each bank-statement line is matched by our payment reference. A line is accepted only if the amount is
    exactly the net pay; accepted lines mark the payment PAID (if needed) and reconciled. Everything else is
    reported back unchanged so a person can investigate."""
    result = {"matched": [], "already_reconciled": [], "amount_mismatch": [], "unknown_reference": [],
              "duplicate_in_statement": []}
    seen = set()
    now = datetime.utcnow()
    for ln in body.lines:
        ref = ln.reference.strip()
        if ref in seen:
            result["duplicate_in_statement"].append(ref)
            continue
        seen.add(ref)
        p = db.query(Payment).filter_by(reference=ref).first()
        if p is None:
            result["unknown_reference"].append(ref)
            continue
        expected = p.record.net.quantize(CENT)
        if ln.amount.quantize(CENT) != expected:
            result["amount_mismatch"].append({"reference": ref, "expected": f"{expected:.2f}", "statement": f"{ln.amount:.2f}"})
            continue
        if p.reconciled_at is not None:
            result["already_reconciled"].append(ref)
            continue
        if p.status != "PAID":
            p.status, p.paid_at, p.failure_reason = "PAID", p.paid_at or now, None
        if ln.bank_reference:
            p.bank_reference = ln.bank_reference[:60]
        p.reconciled_at, p.reconciled_by, p.updated_by = now, actor.id, actor.id
        result["matched"].append(ref)
    audit(db, "payment.reconcile", "SUCCESS", user=actor, request=request, resource_type="payment", resource_id=None,
          details={k: len(v) for k, v in result.items()}, signed=True)
    db.commit()
    result["summary"] = {k: len(v) for k, v in result.items()}
    return result


@router.get("/payroll/runs/{run_id}/payments/xlsx")
def bank_file(run_id: int, request: Request, actor=Depends(require_permission("payment:manage")),
              db: Session = Depends(get_db)):
    """Bank transfer list for a processed run (contains full bank accounts: Finance only, audited)."""
    run = db.get(PayrollRun, run_id)
    if run is None:
        raise HTTPException(404, "Payroll run not found")
    rows = []
    for p, e in (db.query(Payment, Employee).join(Employee, Payment.employee_id == Employee.id)
                 .filter(Payment.run_id == run_id).order_by(Payment.reference)):
        rows.append({"reference": p.reference, "employee": f"{e.employee_number} {e.first_name} {e.last_name}",
                     "bank_account": e.bank_account or "(missing)", "amount": f"{p.record.net:.2f}", "status": p.status})
    audit(db, "payment.bank_file", "SUCCESS", user=actor, request=request, resource_type="payroll_run",
          resource_id=run_id, details={"payments": len(rows)}, signed=True)
    db.commit()
    cols = [("reference", "Payment reference", "text"), ("employee", "Employee", "text"),
            ("bank_account", "Bank account", "text"), ("amount", "Amount", "money"), ("status", "Status", "text")]
    return exports.respond("xlsx", f"bank_transfers_{run.period_label}", f"Bank transfers {run.period_label}",
                           "", cols, rows)
