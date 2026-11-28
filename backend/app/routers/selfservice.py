"""Employee self-service portal.

Every endpoint works on the employee linked to the signed-in account (users.employee_id) and takes NO
employee id from the request, so an employee can only ever reach their own data.
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import settings_store, timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import (AttendanceRecord, Contract, Department, Employee, LeaveRequest, LeaveType, PayrollRecord,
                      PayrollRun, SalaryRate)
from . import attendance as att
from . import leave as lv
from .payslips import build_payslip, mask, pdf_response

router = APIRouter(prefix="/self", tags=["self-service"])


def me(db, actor) -> Employee:
    if not actor.employee_id:
        raise HTTPException(403, "This account is not linked to an employee record")
    e = db.get(Employee, actor.employee_id)
    if e is None:
        raise HTTPException(403, "This account is not linked to an employee record")
    return e


@router.get("/profile")
def profile(request: Request, actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    d = db.get(Department, e.department_id)
    return {"employee_number": e.employee_number, "first_name": e.first_name, "last_name": e.last_name,
            "email": e.email, "category": e.category, "status": e.status,
            "department": f"{d.code} – {d.name}" if d else None,
            "hire_date": e.hire_date.isoformat() if e.hire_date else None,
            "national_id": e.national_id, "date_of_birth": e.date_of_birth, "phone": e.phone, "address": e.address,
            "bank_account_masked": mask(e.bank_account)}


@router.get("/contracts")
def contracts(actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    return [{"id": c.id, "contract_type": c.contract_type, "position_title": c.position_title,
             "start_date": c.start_date.isoformat(), "end_date": c.end_date.isoformat() if c.end_date else None,
             "status": c.status} for c in db.query(Contract).filter_by(employee_id=e.id).order_by(Contract.start_date.desc())]


@router.get("/salary")
def salary(actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    """Approved (ACTIVE) rates only; pending requests are internal to Finance."""
    e = me(db, actor)
    today = timeutil.now_local(db).date()
    rates = (db.query(SalaryRate).filter_by(employee_id=e.id, status="ACTIVE").order_by(SalaryRate.effective_from).all())
    current = next((r for r in reversed(rates) if r.effective_from <= today and (r.effective_to is None or r.effective_to >= today)), None)
    return {"current": {"amount": f"{current.amount:.2f}", "effective_from": current.effective_from.isoformat()} if current else None,
            "history": [{"amount": f"{r.amount:.2f}", "effective_from": r.effective_from.isoformat(),
                         "effective_to": r.effective_to.isoformat() if r.effective_to else None} for r in rates]}


def _my_record(db, e, run_id):
    run = db.get(PayrollRun, run_id)
    rec = db.query(PayrollRecord).filter_by(run_id=run_id, employee_id=e.id).first() if run else None
    if rec is None or run.status != "PROCESSED":  # never drafts, never other people's records
        raise HTTPException(404, "Payslip not found")
    return rec, run


@router.get("/payslips")
def payslips(actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    rows = (db.query(PayrollRecord, PayrollRun).join(PayrollRun, PayrollRecord.run_id == PayrollRun.id)
            .filter(PayrollRecord.employee_id == e.id, PayrollRun.status == "PROCESSED")
            .order_by(PayrollRun.period_label.desc()).all())
    return [{"run_id": run.id, "period_label": run.period_label, "gross": f"{rec.gross:.2f}",
             "deductions": f"{rec.deductions:.2f}", "net": f"{rec.net:.2f}"} for rec, run in rows]


@router.get("/payslips/{run_id}")
def payslip(run_id: int, actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    rec, run = _my_record(db, e, run_id)
    return build_payslip(db, rec, run)


@router.get("/payslips/{run_id}/pdf")
def payslip_pdf(run_id: int, request: Request, actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    rec, run = _my_record(db, e, run_id)
    p = build_payslip(db, rec, run)
    audit(db, "payslip.download", "SUCCESS", user=actor, request=request, resource_type="payslip",
          resource_id=f"{run_id}/{e.id}", details={"self": True})
    db.commit()
    return pdf_response(p)


@router.get("/attendance")
def my_attendance(date_from: date | None = None, date_to: date | None = None, limit: int = 31, offset: int = 0,
                  actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    q = db.query(AttendanceRecord).filter_by(employee_id=e.id)
    if date_from:
        q = q.filter(AttendanceRecord.work_date >= date_from)
    if date_to:
        q = q.filter(AttendanceRecord.work_date <= date_to)
    total = q.count()
    rows = q.order_by(AttendanceRecord.work_date.desc()).offset(max(offset, 0)).limit(min(max(limit, 1), 100)).all()
    today = timeutil.now_local(db).date()
    t = db.query(AttendanceRecord).filter_by(employee_id=e.id, work_date=today).first()
    return {"total": total, "items": [att.out(r) for r in rows],
            "today": att.out(t) if t else None, "self_clock_enabled": settings_store.get_bool(db, "attendance.self_clock")}


def _self_clock_allowed(db):
    if not settings_store.get_bool(db, "attendance.self_clock"):
        raise HTTPException(403, "Self clock-in is disabled; use the HR clock-in desk")


@router.post("/attendance/clock-in", status_code=201)
def my_clock_in(request: Request, actor=Depends(require_permission("self:clock")), db: Session = Depends(get_db)):
    _self_clock_allowed(db)
    e = me(db, actor)
    if e.status != "ACTIVE":
        raise HTTPException(409, f"Your status is {e.status}")
    return att.do_clock_in(db, e, actor, request, note="self-service")


@router.post("/attendance/clock-out")
def my_clock_out(request: Request, actor=Depends(require_permission("self:clock")), db: Session = Depends(get_db)):
    _self_clock_allowed(db)
    return att.do_clock_out(db, me(db, actor), actor, request)


@router.get("/leave/types")
def my_leave_types(actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    return [lv._type_out(t) for t in db.query(LeaveType).filter_by(is_active=True).order_by(LeaveType.id)]


@router.get("/leave/balances")
def my_balances(year: int | None = None, actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    return lv.balances_for(db, me(db, actor).id, year or timeutil.now_local(db).year)


@router.get("/leave/requests")
def my_requests(actor=Depends(require_permission("self:read")), db: Session = Depends(get_db)):
    e = me(db, actor)
    rows = (db.query(LeaveRequest, LeaveType).join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
            .filter(LeaveRequest.employee_id == e.id).order_by(LeaveRequest.start_date.desc()).all())
    return [lv.out(r, t) for r, t in rows]


@router.post("/leave/requests", status_code=201)
def my_request(body: lv.RequestIn, request: Request, actor=Depends(require_permission("self:leave")),
               db: Session = Depends(get_db)):
    body.employee_id = None  # never trusted from the client
    return lv.submit(db, me(db, actor), body, actor, request)


@router.post("/leave/requests/{rid}/cancel")
def my_cancel(rid: int, request: Request, actor=Depends(require_permission("self:leave")), db: Session = Depends(get_db)):
    e = me(db, actor)
    r = db.get(LeaveRequest, rid)
    if r is None or r.employee_id != e.id:
        raise HTTPException(404, "Leave request not found")
    return lv.cancel(db, r, actor, request, "cancelled by employee")
