"""Leave management: configurable leave types, yearly entitlements, balances, requests and approvals.

Rules
  * days = number of weekdays (Mon-Fri) in the range; public holidays are not modelled
  * a request may not cross a calendar year, overlap another PENDING/APPROVED request of the same
    employee, or (for types with requires_balance) exceed the available balance
  * available = entitlement - approved - pending      (entitlement = allocation for the year, else type default)
  * the approver cannot be the requester, nor the employee the leave is for
  * approval re-checks the balance inside the transaction and marks the attendance days ON_LEAVE
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import approvals, timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import AttendanceRecord, Employee, LeaveAllocation, LeaveRequest, LeaveType

router = APIRouter(tags=["leave"])
OPEN = ("PENDING", "APPROVED")


def d1(v) -> str:
    """Days always shown with one decimal: 4 -> '4.0'."""
    return f"{Decimal(v):.1f}"


class TypeIn(BaseModel):
    code: str = Field(min_length=2, max_length=20, pattern=r"^[A-Z0-9_]+$")
    name: str = Field(min_length=2, max_length=80)
    annual_days: Decimal = Field(ge=0, le=365, max_digits=5, decimal_places=1)
    requires_balance: bool = True
    paid: bool = True


class TypePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    annual_days: Decimal | None = Field(default=None, ge=0, le=365, max_digits=5, decimal_places=1)
    requires_balance: bool | None = None
    paid: bool | None = None
    is_active: bool | None = None


class AllocationIn(BaseModel):
    employee_id: int
    leave_type_id: int
    year: int = Field(ge=2000, le=2100)
    days: Decimal = Field(ge=0, le=365, max_digits=5, decimal_places=1)
    note: str | None = Field(default=None, max_length=200)


class RequestIn(BaseModel):
    employee_id: int | None = None  # set by HR; ignored for self-service (the portal uses the user's own employee)
    leave_type_id: int
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=300)


class CommentIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


class RejectIn(BaseModel):
    comment: str = Field(min_length=3, max_length=500)


# ---------------- calculations ----------------
def weekdays(start: date, end: date) -> int:
    n, d = 0, start
    while d <= end:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return n


def entitlement(db, emp_id, lt: LeaveType, year) -> Decimal:
    a = db.query(LeaveAllocation).filter_by(employee_id=emp_id, leave_type_id=lt.id, year=year).first()
    return Decimal(a.days if a else lt.annual_days)


def balance(db, emp_id, lt: LeaveType, year, exclude_id=None) -> dict:
    q = db.query(LeaveRequest).filter(LeaveRequest.employee_id == emp_id, LeaveRequest.leave_type_id == lt.id,
                                      LeaveRequest.start_date >= date(year, 1, 1),
                                      LeaveRequest.start_date <= date(year, 12, 31), LeaveRequest.status.in_(OPEN))
    if exclude_id:
        q = q.filter(LeaveRequest.id != exclude_id)
    used = sum((Decimal(r.days) for r in q if r.status == "APPROVED"), Decimal(0))
    pending = sum((Decimal(r.days) for r in q if r.status == "PENDING"), Decimal(0))
    ent = entitlement(db, emp_id, lt, year)
    return {"leave_type_id": lt.id, "code": lt.code, "name": lt.name, "year": year, "requires_balance": lt.requires_balance,
            "paid": lt.paid, "entitlement": d1(ent) if lt.requires_balance else None, "used": d1(used),
            "pending": d1(pending), "available": d1(ent - used - pending) if lt.requires_balance else None}


def balances_for(db, emp_id, year):
    return [balance(db, emp_id, lt, year) for lt in db.query(LeaveType).filter_by(is_active=True).order_by(LeaveType.id)]


def is_on_approved_leave(db, emp_id: int, day: date) -> bool:
    return db.query(LeaveRequest).filter(LeaveRequest.employee_id == emp_id, LeaveRequest.status == "APPROVED",
                                         LeaveRequest.start_date <= day, LeaveRequest.end_date >= day).first() is not None


def out(r: LeaveRequest, lt: LeaveType | None = None, emp: Employee | None = None):
    o = {"id": r.id, "employee_id": r.employee_id, "leave_type_id": r.leave_type_id, "start_date": r.start_date.isoformat(),
         "end_date": r.end_date.isoformat(), "days": d1(r.days), "reason": r.reason, "status": r.status,
         "requested_by": r.requested_by, "decided_by": r.decided_by, "decision_comment": r.decision_comment,
         "created_at": r.created_at.isoformat()}
    if lt is not None:
        o["leave_type"] = lt.name
    if emp is not None:
        o["employee"] = f"{emp.employee_number} {emp.first_name} {emp.last_name}"
    return o


def _type_out(t):
    return {"id": t.id, "code": t.code, "name": t.name, "annual_days": d1(t.annual_days),
            "requires_balance": t.requires_balance, "paid": t.paid, "is_active": t.is_active}


# ---------------- shared actions (also used by the employee portal) ----------------
def submit(db, emp: Employee, body: RequestIn, actor, request):
    lt = db.get(LeaveType, body.leave_type_id)
    if lt is None or not lt.is_active:
        raise HTTPException(422, "Unknown or inactive leave type")
    if body.end_date < body.start_date:
        raise HTTPException(422, "end_date is before start_date")
    if body.start_date.year != body.end_date.year:
        raise HTTPException(422, "A request cannot cross a calendar year; split it into two requests")
    if (body.end_date - body.start_date).days > 366:
        raise HTTPException(422, "Range too long")
    if emp.status == "TERMINATED":
        raise HTTPException(409, "Employee is terminated")
    days = weekdays(body.start_date, body.end_date)
    if days == 0:
        raise HTTPException(422, "The range contains no working days")
    db.query(Employee).filter_by(id=emp.id).with_for_update().first()  # serialise per employee (MySQL)
    clash = (db.query(LeaveRequest).filter(LeaveRequest.employee_id == emp.id, LeaveRequest.status.in_(OPEN),
                                           LeaveRequest.start_date <= body.end_date,
                                           LeaveRequest.end_date >= body.start_date).first())
    if clash:
        raise HTTPException(409, f"Overlaps request #{clash.id} ({clash.start_date} – {clash.end_date}, {clash.status})")
    if lt.requires_balance:
        avail = Decimal(balance(db, emp.id, lt, body.start_date.year)["available"])
        if days > avail:
            raise HTTPException(422, f"Not enough {lt.name} balance: {days} day(s) requested, {avail} available")
    r = LeaveRequest(employee_id=emp.id, leave_type_id=lt.id, start_date=body.start_date, end_date=body.end_date,
                     days=days, reason=body.reason, status="PENDING", requested_by=actor.id)
    db.add(r)
    db.flush()
    approvals.record(db, "leave_request", r.id, "CREATED", actor, comment=body.reason)
    audit(db, "leave.request", "SUCCESS", user=actor, request=request, resource_type="leave_request",
          resource_id=r.id, details={"employee_id": emp.id, "type": lt.code, "days": days})
    db.commit()
    return out(r, lt, emp)


def cancel(db, r: LeaveRequest, actor, request, comment=None):
    today = timeutil.now_local(db).date()
    if r.status == "PENDING" or (r.status == "APPROVED" and r.start_date > today):
        was = r.status
        r.status, r.decided_by, r.decided_at = "CANCELLED", actor.id, datetime.utcnow()
        if was == "APPROVED":  # undo the ON_LEAVE attendance rows created at approval
            db.query(AttendanceRecord).filter(AttendanceRecord.employee_id == r.employee_id,
                                              AttendanceRecord.work_date >= r.start_date,
                                              AttendanceRecord.work_date <= r.end_date,
                                              AttendanceRecord.status == "ON_LEAVE",
                                              AttendanceRecord.source == "SYSTEM").delete(synchronize_session=False)
        approvals.record(db, "leave_request", r.id, "CANCELLED", actor, comment=comment)
        audit(db, "leave.cancel", "SUCCESS", user=actor, request=request, resource_type="leave_request", resource_id=r.id)
        db.commit()
        return out(r)
    raise HTTPException(409, "Only pending requests, or approved leave that has not started, can be cancelled")


def _request_or_404(db, rid):
    r = db.get(LeaveRequest, rid)
    if r is None:
        raise HTTPException(404, "Leave request not found")
    return r


def _not_own(actor, r):
    if r.requested_by == actor.id or getattr(actor, "employee_id", None) == r.employee_id:
        raise HTTPException(403, "You cannot decide your own leave request")


# ---------------- leave types ----------------
@router.get("/leave/types")
def list_types(actor=Depends(require_permission("leave:read")), db: Session = Depends(get_db)):
    return [_type_out(t) for t in db.query(LeaveType).order_by(LeaveType.id)]


@router.post("/leave/types", status_code=201)
def create_type(body: TypeIn, request: Request, actor=Depends(require_permission("leave_type:manage")),
                db: Session = Depends(get_db)):
    t = LeaveType(**body.model_dump(), is_active=True)
    db.add(t)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Leave type code exists")
    audit(db, "leave_type.create", "SUCCESS", user=actor, request=request, resource_type="leave_type",
          resource_id=t.id, signed=True)
    db.commit()
    return _type_out(t)


@router.patch("/leave/types/{type_id}")
def update_type(type_id: int, body: TypePatch, request: Request, actor=Depends(require_permission("leave_type:manage")),
                db: Session = Depends(get_db)):
    t = db.get(LeaveType, type_id)
    if t is None:
        raise HTTPException(404, "Leave type not found")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in changes.items():
        setattr(t, k, v)
    audit(db, "leave_type.update", "SUCCESS", user=actor, request=request, resource_type="leave_type",
          resource_id=t.id, details={"changed": sorted(changes)}, signed=True)
    db.commit()
    return _type_out(t)


# ---------------- allocations and balances ----------------
@router.put("/leave/allocations")
def set_allocation(body: AllocationIn, request: Request, actor=Depends(require_permission("leave:manage")),
                   db: Session = Depends(get_db)):
    if db.get(Employee, body.employee_id) is None or db.get(LeaveType, body.leave_type_id) is None:
        raise HTTPException(404, "Employee or leave type not found")
    a = db.query(LeaveAllocation).filter_by(employee_id=body.employee_id, leave_type_id=body.leave_type_id,
                                            year=body.year).first()
    if a is None:
        a = LeaveAllocation(employee_id=body.employee_id, leave_type_id=body.leave_type_id, year=body.year, days=0)
        db.add(a)
    a.days, a.note, a.updated_by = body.days, body.note, actor.id
    audit(db, "leave.allocation", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=body.employee_id, details={"leave_type_id": body.leave_type_id, "year": body.year}, signed=True)
    db.commit()
    return balance(db, body.employee_id, db.get(LeaveType, body.leave_type_id), body.year)


@router.get("/leave/balances")
def get_balances(employee_id: int, year: int | None = None, actor=Depends(require_permission("leave:read")),
                 db: Session = Depends(get_db)):
    if db.get(Employee, employee_id) is None:
        raise HTTPException(404, "Employee not found")
    return balances_for(db, employee_id, year or timeutil.now_local(db).year)


# ---------------- requests ----------------
@router.post("/leave/requests", status_code=201)
def hr_submit(body: RequestIn, request: Request, actor=Depends(require_permission("leave:manage")),
              db: Session = Depends(get_db)):
    if body.employee_id is None:
        raise HTTPException(422, "employee_id is required")
    emp = db.get(Employee, body.employee_id)
    if emp is None:
        raise HTTPException(404, "Employee not found")
    return submit(db, emp, body, actor, request)


@router.get("/leave/requests")
def list_requests(status: str | None = None, employee_id: int | None = None, limit: int = 50, offset: int = 0,
                  actor=Depends(require_permission("leave:read")), db: Session = Depends(get_db)):
    q = (db.query(LeaveRequest, LeaveType, Employee).join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
         .join(Employee, LeaveRequest.employee_id == Employee.id))
    if status:
        q = q.filter(LeaveRequest.status == status)
    if employee_id:
        q = q.filter(LeaveRequest.employee_id == employee_id)
    total = q.count()
    rows = q.order_by(LeaveRequest.start_date.desc(), LeaveRequest.id.desc()).offset(max(offset, 0)).limit(min(max(limit, 1), 200))
    return {"total": total, "items": [out(r, lt, e) for r, lt, e in rows]}


@router.post("/leave/requests/{rid}/approve")
def approve(rid: int, request: Request, body: CommentIn | None = None,
            actor=Depends(require_permission("leave:approve")), db: Session = Depends(get_db)):
    r = _request_or_404(db, rid)
    _not_own(actor, r)
    if r.status != "PENDING":
        raise HTTPException(409, f"Request is {r.status}")
    db.query(Employee).filter_by(id=r.employee_id).with_for_update().first()
    lt = db.get(LeaveType, r.leave_type_id)
    if lt.requires_balance:  # re-check inside this transaction (entitlement may have changed)
        b = balance(db, r.employee_id, lt, r.start_date.year, exclude_id=r.id)
        if Decimal(r.days) > Decimal(b["available"]):
            raise HTTPException(409, f"Balance no longer sufficient: {r.days} requested, {b['available']} available")
    r.status, r.decided_by, r.decided_at = "APPROVED", actor.id, datetime.utcnow()
    r.decision_comment = body.comment if body else None
    d, marked = r.start_date, 0
    while d <= r.end_date:  # mark attendance ON_LEAVE (replaces SYSTEM absences; keeps real clock-ins)
        if d.weekday() < 5:
            rec = db.query(AttendanceRecord).filter_by(employee_id=r.employee_id, work_date=d).first()
            if rec is None:
                db.add(AttendanceRecord(employee_id=r.employee_id, work_date=d, status="ON_LEAVE", source="SYSTEM",
                                        recorded_by=actor.id, note=f"leave #{r.id}", minutes_late=0,
                                        worked_minutes=0, overtime_minutes=0))
                marked += 1
            elif rec.status == "ABSENT":
                rec.status, rec.note, rec.source = "ON_LEAVE", f"leave #{r.id}", "SYSTEM"
                marked += 1
        d += timedelta(days=1)
    approvals.record(db, "leave_request", r.id, "APPROVED", actor, level=1, comment=r.decision_comment)
    audit(db, "leave.approve", "SUCCESS", user=actor, request=request, resource_type="leave_request", resource_id=r.id,
          details={"attendance_days": marked}, signed=True)
    db.commit()
    return out(r, lt)


@router.post("/leave/requests/{rid}/reject")
def reject(rid: int, body: RejectIn, request: Request, actor=Depends(require_permission("leave:approve")),
           db: Session = Depends(get_db)):
    r = _request_or_404(db, rid)
    _not_own(actor, r)
    if r.status != "PENDING":
        raise HTTPException(409, f"Request is {r.status}")
    r.status, r.decided_by, r.decided_at, r.decision_comment = "REJECTED", actor.id, datetime.utcnow(), body.comment
    approvals.record(db, "leave_request", r.id, "REJECTED", actor, comment=body.comment)
    audit(db, "leave.reject", "SUCCESS", user=actor, request=request, resource_type="leave_request", resource_id=r.id,
          signed=True)
    db.commit()
    return out(r)


@router.post("/leave/requests/{rid}/cancel")
def hr_cancel(rid: int, request: Request, body: CommentIn | None = None,
              actor=Depends(require_permission("leave:manage")), db: Session = Depends(get_db)):
    return cancel(db, _request_or_404(db, rid), actor, request, body.comment if body else None)


@router.get("/leave/requests/{rid}/history")
def request_history(rid: int, actor=Depends(require_permission("leave:read")), db: Session = Depends(get_db)):
    _request_or_404(db, rid)
    return approvals.history(db, "leave_request", rid)
