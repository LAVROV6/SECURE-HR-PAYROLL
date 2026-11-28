"""Attendance: clock-in / clock-out, manual corrections, absence marking, history and monthly summary.

Rules (all configurable by an administrator in Settings):
  late      = arrival more than `attendance.late_grace_minutes` after `attendance.work_start`
  worked    = clock_out - clock_in
  overtime  = worked - `attendance.standard_hours` (if positive)
Saturdays and Sundays are not marked absent automatically.
"""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import approvals, settings_store, timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import AttendanceRecord, Employee

router = APIRouter(tags=["attendance"])
PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class ClockIn(BaseModel):
    employee_id: int
    note: str | None = Field(default=None, max_length=200)


class ManualIn(BaseModel):
    employee_id: int
    work_date: date
    status: str = Field(default="PRESENT", pattern="^(PRESENT|ABSENT|ON_LEAVE)$")
    clock_in: str | None = Field(default=None, pattern=HHMM)
    clock_out: str | None = Field(default=None, pattern=HHMM)
    note: str = Field(min_length=3, max_length=200)  # a reason is required for every manual entry


class MarkAbsent(BaseModel):
    work_date: date


# ---------------- rules ----------------
def rules(db):
    h, m = map(int, settings_store.get(db, "attendance.work_start").split(":"))
    return {"start": time(h, m), "standard": settings_store.get_int(db, "attendance.standard_hours") * 60,
            "grace": settings_store.get_int(db, "attendance.late_grace_minutes")}


def compute(rec: AttendanceRecord, r: dict):
    """Fills status / minutes_late / worked / overtime from the clock times."""
    if rec.status in ("ABSENT", "ON_LEAVE") and rec.clock_in is None:
        rec.minutes_late = rec.worked_minutes = rec.overtime_minutes = 0
        return
    start = datetime.combine(rec.work_date, r["start"])
    late = max(0, int((rec.clock_in - start).total_seconds() // 60))
    rec.minutes_late = late if late > r["grace"] else 0
    rec.status = "LATE" if late > r["grace"] else "PRESENT"
    if rec.clock_out:
        rec.worked_minutes = int((rec.clock_out - rec.clock_in).total_seconds() // 60)
        rec.overtime_minutes = max(0, rec.worked_minutes - r["standard"])
    else:
        rec.worked_minutes = rec.overtime_minutes = 0


def is_on_approved_leave(db, emp_id: int, day: date) -> bool:
    """True if the employee has APPROVED leave covering `day` (leave module)."""
    from .leave import is_on_approved_leave as check
    return check(db, emp_id, day)


def out(rec: AttendanceRecord, emp: Employee | None = None):
    o = {"id": rec.id, "employee_id": rec.employee_id, "work_date": rec.work_date.isoformat(),
         "clock_in": rec.clock_in.strftime("%H:%M") if rec.clock_in else None,
         "clock_out": rec.clock_out.strftime("%H:%M") if rec.clock_out else None,
         "status": rec.status, "minutes_late": rec.minutes_late,
         "worked_hours": round(rec.worked_minutes / 60, 2), "overtime_hours": round(rec.overtime_minutes / 60, 2),
         "source": rec.source, "note": rec.note}
    if emp is not None:
        o["employee"] = f"{emp.employee_number} {emp.first_name} {emp.last_name}"
    return o


def _active_employee(db, emp_id):
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "Employee not found")
    if e.status != "ACTIVE":
        raise HTTPException(409, f"Employee is {e.status}; only ACTIVE employees can clock in")
    return e


# ---------------- shared actions (also used by the self-service portal) ----------------
def do_clock_in(db, emp, actor, request, note=None):
    now = timeutil.now_local(db)
    rec = db.query(AttendanceRecord).filter_by(employee_id=emp.id, work_date=now.date()).first()
    if rec is not None and rec.clock_in is not None:
        raise HTTPException(409, f"Already clocked in today at {rec.clock_in:%H:%M}")
    if rec is None:
        rec = AttendanceRecord(employee_id=emp.id, work_date=now.date(), source="CLOCK")
        db.add(rec)
    rec.clock_in, rec.status, rec.note, rec.recorded_by, rec.source = now, "PRESENT", note, actor.id, "CLOCK"
    compute(rec, rules(db))
    try:
        db.flush()
    except IntegrityError:  # two clock-ins at the same moment
        db.rollback()
        raise HTTPException(409, "Already clocked in today")
    audit(db, "attendance.clock_in", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=emp.id, details={"status": rec.status})
    db.commit()
    return out(rec, emp)


def do_clock_out(db, emp, actor, request):
    now = timeutil.now_local(db)
    rec = db.query(AttendanceRecord).filter_by(employee_id=emp.id, work_date=now.date()).first()
    if rec is None or rec.clock_in is None:
        raise HTTPException(409, "Not clocked in today")
    if rec.clock_out is not None:
        raise HTTPException(409, f"Already clocked out at {rec.clock_out:%H:%M}")
    rec.clock_out = now
    compute(rec, rules(db))
    audit(db, "attendance.clock_out", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=emp.id)
    db.commit()
    return out(rec, emp)


def summary_rows(db, period: str, employee_ids=None):
    y, m = map(int, period.split("-"))
    first = date(y, m, 1)
    last = (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
    q = db.query(AttendanceRecord).filter(AttendanceRecord.work_date >= first, AttendanceRecord.work_date <= last)
    if employee_ids is not None:
        q = q.filter(AttendanceRecord.employee_id.in_(employee_ids))
    acc = {}
    for r in q:
        a = acc.setdefault(r.employee_id, {"employee_id": r.employee_id, "present_days": 0, "late_days": 0,
                                           "late_minutes": 0, "absent_days": 0, "leave_days": 0,
                                           "worked_minutes": 0, "overtime_minutes": 0})
        if r.status in ("PRESENT", "LATE"):
            a["present_days"] += 1
        a["late_days"] += r.status == "LATE"
        a["late_minutes"] += r.minutes_late
        a["absent_days"] += r.status == "ABSENT"
        a["leave_days"] += r.status == "ON_LEAVE"
        a["worked_minutes"] += r.worked_minutes
        a["overtime_minutes"] += r.overtime_minutes
    emps = {e.id: e for e in db.query(Employee).filter(Employee.id.in_(acc))} if acc else {}
    rows = []
    for eid, a in sorted(acc.items()):
        e = emps[eid]
        rows.append({**{k: v for k, v in a.items() if not k.endswith("minutes") or k == "late_minutes"},
                     "employee": f"{e.employee_number} {e.first_name} {e.last_name}",
                     "worked_hours": round(a["worked_minutes"] / 60, 2),
                     "overtime_hours": round(a["overtime_minutes"] / 60, 2)})
    return rows


# ---------------- endpoints ----------------
@router.post("/attendance/clock-in", status_code=201)
def clock_in(body: ClockIn, request: Request, actor=Depends(require_permission("attendance:manage")),
             db: Session = Depends(get_db)):
    return do_clock_in(db, _active_employee(db, body.employee_id), actor, request, body.note)


@router.post("/attendance/clock-out")
def clock_out(body: ClockIn, request: Request, actor=Depends(require_permission("attendance:manage")),
              db: Session = Depends(get_db)):
    e = db.get(Employee, body.employee_id)
    if e is None:
        raise HTTPException(404, "Employee not found")
    return do_clock_out(db, e, actor, request)


@router.put("/attendance")
def manual_entry(body: ManualIn, request: Request, actor=Depends(require_permission("attendance:manage")),
                 db: Session = Depends(get_db)):
    """Create or correct one day. Every change is audited and kept in the record's history."""
    e = db.get(Employee, body.employee_id)
    if e is None:
        raise HTTPException(404, "Employee not found")
    if body.work_date > timeutil.now_local(db).date():
        raise HTTPException(422, "work_date cannot be in the future")
    if body.status == "PRESENT" and not body.clock_in:
        raise HTTPException(422, "clock_in is required for a PRESENT day")
    if body.status != "PRESENT" and (body.clock_in or body.clock_out):
        raise HTTPException(422, "ABSENT / ON_LEAVE days have no clock times")
    cin = datetime.combine(body.work_date, time.fromisoformat(body.clock_in)) if body.clock_in else None
    cout = datetime.combine(body.work_date, time.fromisoformat(body.clock_out)) if body.clock_out else None
    if cin and cout and cout <= cin:
        raise HTTPException(422, "clock_out must be after clock_in")
    rec = db.query(AttendanceRecord).filter_by(employee_id=e.id, work_date=body.work_date).first()
    before = out(rec) if rec else None
    if rec is None:
        rec = AttendanceRecord(employee_id=e.id, work_date=body.work_date)
        db.add(rec)
    rec.clock_in, rec.clock_out, rec.status = cin, cout, body.status
    rec.source, rec.note, rec.recorded_by = "MANUAL", body.note, actor.id
    compute(rec, rules(db))
    db.flush()
    changed = sorted(k for k in ("clock_in", "clock_out", "status") if not before or before[k] != out(rec)[k])
    approvals.record(db, "attendance", rec.id, "MODIFIED" if before else "CREATED", actor,
                     comment=f"{', '.join(changed) or 'no change'}: {body.note}")
    audit(db, "attendance.correct" if before else "attendance.create", "SUCCESS", user=actor, request=request,
          resource_type="attendance", resource_id=rec.id, details={"changed": changed}, signed=True)
    db.commit()
    return out(rec, e)


@router.post("/attendance/mark-absences")
def mark_absences(body: MarkAbsent, request: Request, actor=Depends(require_permission("attendance:manage")),
                  db: Session = Depends(get_db)):
    """Creates ABSENT (or ON_LEAVE) rows for ACTIVE employees with no record on a past or current weekday."""
    if body.work_date > timeutil.now_local(db).date():
        raise HTTPException(422, "work_date cannot be in the future")
    if body.work_date.weekday() >= 5:
        raise HTTPException(422, "work_date is a weekend")
    have = {r.employee_id for r in db.query(AttendanceRecord.employee_id).filter_by(work_date=body.work_date)}
    absent = leave = 0
    for e in db.query(Employee).filter_by(status="ACTIVE"):
        if e.id in have or (e.hire_date and e.hire_date > body.work_date):
            continue
        on_leave = is_on_approved_leave(db, e.id, body.work_date)
        db.add(AttendanceRecord(employee_id=e.id, work_date=body.work_date, source="SYSTEM", recorded_by=actor.id,
                                status="ON_LEAVE" if on_leave else "ABSENT"))
        leave += on_leave
        absent += not on_leave
    audit(db, "attendance.mark_absences", "SUCCESS", user=actor, request=request, resource_type="attendance",
          resource_id=body.work_date.isoformat(), details={"absent": absent, "on_leave": leave})
    db.commit()
    return {"absent": absent, "on_leave": leave}


@router.get("/attendance")
def list_attendance(employee_id: int | None = None, date_from: date | None = None, date_to: date | None = None,
                    status: str | None = None, limit: int = 50, offset: int = 0,
                    actor=Depends(require_permission("attendance:read")), db: Session = Depends(get_db)):
    q = db.query(AttendanceRecord, Employee).join(Employee, AttendanceRecord.employee_id == Employee.id)
    if employee_id:
        q = q.filter(AttendanceRecord.employee_id == employee_id)
    if date_from:
        q = q.filter(AttendanceRecord.work_date >= date_from)
    if date_to:
        q = q.filter(AttendanceRecord.work_date <= date_to)
    if status:
        q = q.filter(AttendanceRecord.status == status)
    total = q.count()
    rows = (q.order_by(AttendanceRecord.work_date.desc(), Employee.employee_number)
            .offset(max(offset, 0)).limit(min(max(limit, 1), 200)).all())
    return {"total": total, "items": [out(r, e) for r, e in rows]}


@router.get("/attendance/summary")
def attendance_summary(period: str, actor=Depends(require_permission("attendance:read")),
                       db: Session = Depends(get_db)):
    import re
    if not re.match(PERIOD, period):
        raise HTTPException(422, "period must look like 2026-11")
    return summary_rows(db, period)


@router.get("/attendance/{record_id}/history")
def attendance_history(record_id: int, actor=Depends(require_permission("attendance:read")),
                       db: Session = Depends(get_db)):
    if db.get(AttendanceRecord, record_id) is None:
        raise HTTPException(404, "Not found")
    return approvals.history(db, "attendance", record_id)
