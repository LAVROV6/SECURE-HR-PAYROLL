"""Employee onboarding / offboarding checklists and employment history."""
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import (Contract, Department, Employee, EmploymentEvent, LeaveRequest, LifecycleTask, RefreshToken,
                      User, UserPublicKey)

router = APIRouter(tags=["lifecycle"])

ONBOARDING = ["Employment contract signed", "Bank account details collected", "Self-service portal account requested",
              "IT account and university e-mail created", "Orientation / induction completed"]
OFFBOARDING = ["University ID card and equipment returned", "Final attendance and leave confirmed",
               "Portal and system access revoked", "Final payroll checked by Finance", "Exit interview held"]


class OffboardIn(BaseModel):
    last_working_day: date
    reason: str = Field(min_length=3, max_length=200)


class TaskIn(BaseModel):
    process: str = Field(pattern="^(ONBOARDING|OFFBOARDING)$")
    title: str = Field(min_length=3, max_length=150)


class TaskDone(BaseModel):
    done: bool = True
    note: str | None = Field(default=None, max_length=200)


def record_event(db, emp_id, event_type, actor, details=None, effective=None):
    db.add(EmploymentEvent(employee_id=emp_id, event_type=event_type, details=details,
                           effective_date=effective or timeutil.now_local(db).date(),
                           created_by=actor.id if actor else None))


def _emp(db, emp_id):
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "Employee not found")
    return e


def _task_out(t, names):
    return {"id": t.id, "process": t.process, "title": t.title, "done": t.done_at is not None,
            "done_at": t.done_at.isoformat() if t.done_at else None, "done_by": names.get(t.done_by), "note": t.note}


def _create_tasks(db, emp_id, process, titles):
    if db.query(LifecycleTask).filter_by(employee_id=emp_id, process=process).count():
        raise HTTPException(409, f"{process.title()} already started for this employee")
    for i, title in enumerate(titles):
        db.add(LifecycleTask(employee_id=emp_id, process=process, title=title, sort=i))


@router.get("/employees/{emp_id}/history")
def employment_history(emp_id: int, actor=Depends(require_permission("employee:read")), db: Session = Depends(get_db)):
    _emp(db, emp_id)
    rows = (db.query(EmploymentEvent).filter_by(employee_id=emp_id)
            .order_by(EmploymentEvent.effective_date.desc(), EmploymentEvent.id.desc()).all())
    names = {u.id: u.username for u in db.query(User).filter(User.id.in_({r.created_by for r in rows}))} if rows else {}
    return [{"id": r.id, "event_type": r.event_type, "effective_date": r.effective_date.isoformat(),
             "details": r.details, "by": names.get(r.created_by), "at": r.created_at.isoformat()} for r in rows]


@router.get("/employees/{emp_id}/lifecycle")
def lifecycle(emp_id: int, actor=Depends(require_permission("employee:read")), db: Session = Depends(get_db)):
    _emp(db, emp_id)
    tasks = db.query(LifecycleTask).filter_by(employee_id=emp_id).order_by(LifecycleTask.process, LifecycleTask.sort).all()
    names = {u.id: u.username for u in db.query(User).filter(User.id.in_({t.done_by for t in tasks}))} if tasks else {}
    out = {"ONBOARDING": [], "OFFBOARDING": []}
    for t in tasks:
        out[t.process].append(_task_out(t, names))
    return {p: {"tasks": v, "done": sum(x["done"] for x in v), "total": len(v)} for p, v in out.items()}


@router.post("/employees/{emp_id}/onboarding", status_code=201)
def start_onboarding(emp_id: int, request: Request, actor=Depends(require_permission("employee:update")),
                     db: Session = Depends(get_db)):
    e = _emp(db, emp_id)
    if e.status == "TERMINATED":
        raise HTTPException(409, "Employee is terminated")
    _create_tasks(db, emp_id, "ONBOARDING", ONBOARDING)
    record_event(db, emp_id, "ONBOARDING_STARTED", actor)
    audit(db, "employee.onboarding_start", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=emp_id)
    db.commit()
    return lifecycle(emp_id, actor, db)


@router.post("/employees/{emp_id}/lifecycle-tasks", status_code=201)
def add_task(emp_id: int, body: TaskIn, request: Request, actor=Depends(require_permission("employee:update")),
             db: Session = Depends(get_db)):
    _emp(db, emp_id)
    n = db.query(LifecycleTask).filter_by(employee_id=emp_id, process=body.process).count()
    t = LifecycleTask(employee_id=emp_id, process=body.process, title=body.title.strip(), sort=n)
    db.add(t)
    db.flush()
    audit(db, "employee.task_add", "SUCCESS", user=actor, request=request, resource_type="lifecycle_task", resource_id=t.id)
    db.commit()
    return _task_out(t, {})


@router.post("/lifecycle-tasks/{task_id}")
def set_task(task_id: int, body: TaskDone, request: Request, actor=Depends(require_permission("employee:update")),
             db: Session = Depends(get_db)):
    t = db.get(LifecycleTask, task_id)
    if t is None:
        raise HTTPException(404, "Task not found")
    t.done_at, t.done_by = (datetime.utcnow(), actor.id) if body.done else (None, None)
    t.note = body.note
    db.flush()
    remaining = db.query(LifecycleTask).filter_by(employee_id=t.employee_id, process=t.process, done_at=None).count()
    if remaining == 0 and body.done:
        record_event(db, t.employee_id, f"{t.process}_COMPLETED", actor)
    audit(db, "employee.task_update", "SUCCESS", user=actor, request=request, resource_type="lifecycle_task",
          resource_id=t.id, details={"done": body.done})
    db.commit()
    return _task_out(t, {actor.id: actor.username})


@router.post("/employees/{emp_id}/offboard")
def offboard(emp_id: int, body: OffboardIn, request: Request, actor=Depends(require_permission("employee:update")),
             db: Session = Depends(get_db)):
    """One transaction: TERMINATED status, active contracts ended on the last day, leave after the last day
    cancelled, portal accounts deactivated (sessions and signing keys revoked), offboarding checklist created."""
    e = _emp(db, emp_id)
    if e.status == "TERMINATED":
        raise HTTPException(409, "Employee is already terminated")
    if e.hire_date and body.last_working_day < e.hire_date:
        raise HTTPException(422, "last_working_day is before the hire date")
    try:
        old_status, e.status = e.status, "TERMINATED"
        ended = 0
        for c in db.query(Contract).filter_by(employee_id=emp_id, status="ACTIVE"):
            c.status = "ENDED"
            if c.end_date is None or c.end_date > body.last_working_day:
                c.end_date = max(body.last_working_day, c.start_date)
            ended += 1
        cancelled = 0
        for r in db.query(LeaveRequest).filter(LeaveRequest.employee_id == emp_id,
                                               LeaveRequest.status.in_(["PENDING", "APPROVED"]),
                                               LeaveRequest.start_date > body.last_working_day):
            r.status, r.decided_by, r.decided_at, r.decision_comment = "CANCELLED", actor.id, datetime.utcnow(), "offboarding"
            cancelled += 1
        now, accounts = datetime.utcnow(), 0
        for u in db.query(User).filter_by(employee_id=emp_id, is_active=True):
            u.is_active = False
            accounts += 1
            for t in db.query(RefreshToken).filter_by(user_id=u.id, revoked_at=None):
                t.revoked_at = now
            for k in db.query(UserPublicKey).filter_by(user_id=u.id, revoked_at=None):
                k.revoked_at = now
        _create_tasks(db, emp_id, "OFFBOARDING", OFFBOARDING)
        record_event(db, emp_id, "OFFBOARDED", actor, effective=body.last_working_day,
                     details={"from_status": old_status, "reason": body.reason, "contracts_ended": ended,
                              "leave_cancelled": cancelled, "accounts_deactivated": accounts})
        audit(db, "employee.offboard", "SUCCESS", user=actor, request=request, resource_type="employee",
              resource_id=emp_id, details={"contracts_ended": ended, "leave_cancelled": cancelled,
                                           "accounts_deactivated": accounts}, signed=True)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    return {"status": e.status, "contracts_ended": ended, "leave_cancelled": cancelled, "accounts_deactivated": accounts}


def dept_code(db, dept_id):
    d = db.get(Department, dept_id)
    return d.code if d else dept_id
