"""Payslips (JSON + PDF) and salary history."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import require_permission
from ..models import (Contract, Department, Employee, PayrollRecord, PayrollRecordItem, PayrollRun,
                      SalaryRate, User)
from ..pdf import payslip_pdf

router = APIRouter(tags=["payslips"])


def mask(acc):
    if not acc:
        return None
    tail = acc[-4:] if len(acc) >= 4 else acc
    return "•••• " + tail


def payment_info(db, rec, run):
    """(payment status, payment reference) shown on the payslip."""
    from ..models import Payment
    pay = db.query(Payment).filter_by(record_id=rec.id).first()
    return (pay.status, pay.reference) if pay else ("NOT YET PAYABLE", None)


def build_payslip(db, rec: PayrollRecord, run: PayrollRun) -> dict:
    emp = db.get(Employee, rec.employee_id)
    dept = db.get(Department, emp.department_id)
    # the contract in force during the pay period (latest start), not merely the newest contract
    contract = (db.query(Contract).filter(Contract.employee_id == emp.id, Contract.start_date <= run.end_date,
                                          (Contract.end_date.is_(None)) | (Contract.end_date >= run.start_date))
                .order_by(Contract.start_date.desc()).first())
    items = db.query(PayrollRecordItem).filter_by(record_id=rec.id).order_by(PayrollRecordItem.id).all()
    status, ref = payment_info(db, rec, run)
    return {
        "payslip_number": f"PS-{run.period_label}-{run.id:04d}-{emp.id:05d}",
        "run_id": run.id, "run_status": run.status, "period_label": run.period_label,
        "start_date": run.start_date.isoformat(), "end_date": run.end_date.isoformat(),
        "processed_at": run.processed_at.isoformat() if run.processed_at else None,
        "currency": settings.currency,
        "employee": {"id": emp.id, "employee_number": emp.employee_number, "first_name": emp.first_name,
                     "last_name": emp.last_name, "category": emp.category,
                     "department": f"{dept.code} – {dept.name}" if dept else None,
                     "position": contract.position_title if contract else None,
                     "bank_account_masked": mask(emp.bank_account)},
        "basic": str(rec.basic), "allowances": str(rec.allowances), "bonuses": str(rec.bonuses),
        "overtime": str(rec.overtime), "gross": str(rec.gross), "deductions": str(rec.deductions),
        "net": str(rec.net), "payment_status": status, "payment_reference": ref,
        "items": [{"kind": i.kind, "name": i.name, "amount": str(i.amount),
                   "hours": str(i.hours) if i.hours is not None else None,
                   "hourly_rate": str(i.hourly_rate) if i.hourly_rate is not None else None} for i in items],
    }


def load_record(db, run_id, emp_id):
    run = db.get(PayrollRun, run_id)
    rec = db.query(PayrollRecord).filter_by(run_id=run_id, employee_id=emp_id).first() if run else None
    if rec is None:
        raise HTTPException(404, "No payslip for this employee in this run")
    return rec, run


def pdf_response(payslip: dict) -> Response:
    e = payslip["employee"]
    name = f"payslip_{payslip['period_label']}_{e['employee_number']}.pdf"
    return Response(payslip_pdf(payslip), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/payroll/runs/{run_id}/payslips/{emp_id}")
def get_payslip(run_id: int, emp_id: int, actor=Depends(require_permission("payslip:read")),
                db: Session = Depends(get_db)):
    rec, run = load_record(db, run_id, emp_id)
    return build_payslip(db, rec, run)


@router.get("/payroll/runs/{run_id}/payslips/{emp_id}/pdf")
def get_payslip_pdf(run_id: int, emp_id: int, request: Request, actor=Depends(require_permission("payslip:read")),
                    db: Session = Depends(get_db)):
    rec, run = load_record(db, run_id, emp_id)
    p = build_payslip(db, rec, run)
    audit(db, "payslip.download", "SUCCESS", user=actor, request=request, resource_type="payslip",
          resource_id=f"{run_id}/{emp_id}")
    db.commit()
    return pdf_response(p)


@router.get("/employees/{emp_id}/salary-history")
def salary_history(emp_id: int, actor=Depends(require_permission("salary_rate:read")),
                   db: Session = Depends(get_db)):
    """Timeline of monthly rates with the change against the previous rate."""
    if db.get(Employee, emp_id) is None:
        raise HTTPException(404, "Employee not found")
    rates = db.query(SalaryRate).filter_by(employee_id=emp_id).order_by(SalaryRate.effective_from).all()
    names = {u.id: u.username for u in db.query(User).filter(User.id.in_({r.changed_by for r in rates if r.changed_by}))}
    out, prev = [], None
    for r in rates:
        status = getattr(r, "status", "ACTIVE")
        change = None
        if prev is not None and status == "ACTIVE":
            change = {"amount": str(r.amount - prev), "percent": f"{(r.amount - prev) / prev * 100:.2f}"}
        out.append({"id": r.id, "amount": str(r.amount), "effective_from": r.effective_from.isoformat(),
                    "effective_to": r.effective_to.isoformat() if r.effective_to else None,
                    "reason": r.reason, "changed_by": names.get(r.changed_by), "status": status, "change": change})
        if status == "ACTIVE":
            prev = r.amount
    return out
