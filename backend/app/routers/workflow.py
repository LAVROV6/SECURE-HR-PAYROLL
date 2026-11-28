"""Approvals inbox (what the current user may approve now) and system settings."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import approvals, settings_store
from ..audit import audit
from ..db import get_db
from ..deps import require_permission, user_permissions
from ..models import Employee, LeaveRequest, LeaveType, PayrollRun, SalaryRate, User

router = APIRouter(tags=["workflow"])


class SettingIn(BaseModel):
    value: str = Field(min_length=1, max_length=200)


@router.get("/approvals/pending")
def pending(actor=Depends(require_permission("approval:read")), db: Session = Depends(get_db)):
    """Only items this user is allowed to decide: never their own requests, never a level they already approved."""
    perms = user_permissions(actor)
    out = {"salary_rates": [], "payroll_runs": []}
    if "salary_rate:approve" in perms:
        rows = (db.query(SalaryRate, Employee).join(Employee, SalaryRate.employee_id == Employee.id)
                .filter(SalaryRate.status == "PENDING", SalaryRate.changed_by != actor.id)
                .order_by(SalaryRate.id).all())
        names = {u.id: u.username for u in db.query(User).filter(User.id.in_({r.changed_by for r, _ in rows}))} if rows else {}
        for r, e in rows:
            current = (db.query(SalaryRate).filter(SalaryRate.employee_id == e.id, SalaryRate.status == "ACTIVE",
                                                   SalaryRate.effective_from <= r.effective_from)
                       .order_by(SalaryRate.effective_from.desc()).first())
            out["salary_rates"].append({
                "id": r.id, "employee_id": e.id, "employee": f"{e.employee_number} {e.first_name} {e.last_name}",
                "amount": str(r.amount), "current_amount": str(current.amount) if current else None,
                "effective_from": r.effective_from.isoformat(), "reason": r.reason,
                "requested_by": names.get(r.changed_by)})
    if "payroll_run:approve" in perms:
        for run in db.query(PayrollRun).filter(PayrollRun.status == "CALCULATED",
                                               PayrollRun.created_by != actor.id).order_by(PayrollRun.id):
            if actor.id in approvals.approvers_so_far(db, "payroll_run", run.id):
                continue
            out["payroll_runs"].append({"id": run.id, "period_label": run.period_label,
                                        "total_net": str(run.total_net), "level": run.approvals_done + 1,
                                        "of": run.approvals_required})
    if "leave:approve" in perms:
        out["leave_requests"] = []
        rows = (db.query(LeaveRequest, LeaveType, Employee).join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
                .join(Employee, LeaveRequest.employee_id == Employee.id)
                .filter(LeaveRequest.status == "PENDING", LeaveRequest.requested_by != actor.id)
                .order_by(LeaveRequest.start_date).all())
        for r, lt, e in rows:
            if getattr(actor, "employee_id", None) == e.id:
                continue
            out["leave_requests"].append({"id": r.id, "employee": f"{e.employee_number} {e.first_name} {e.last_name}",
                                          "leave_type": lt.name, "start_date": r.start_date.isoformat(),
                                          "end_date": r.end_date.isoformat(), "days": f"{r.days:.1f}", "reason": r.reason})
    out["count"] = sum(len(v) for v in out.values() if isinstance(v, list))
    return out


@router.get("/settings")
def get_settings(actor=Depends(require_permission("settings:read")), db: Session = Depends(get_db)):
    return settings_store.all_settings(db)


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, request: Request, actor=Depends(require_permission("settings:update")),
                db: Session = Depends(get_db)):
    try:
        value = settings_store.set_value(db, key, body.value, actor.id)
    except KeyError:
        raise HTTPException(404, "Unknown setting")
    except (ValueError, TypeError) as e:
        raise HTTPException(422, f"{key}: {e}")
    audit(db, "setting.update", "SUCCESS", user=actor, request=request, resource_type="setting", resource_id=key,
          details={"value": value}, signed=True)
    db.commit()
    return {"key": key, "value": value}
