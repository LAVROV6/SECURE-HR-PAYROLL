from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..crypto import blind_index
from ..db import get_db
from ..deps import require_permission, user_permissions
from ..models import Contract, Department, Employee
from .lifecycle import dept_code, record_event

router = APIRouter(tags=["hr"])
CATEGORIES = "^(ACADEMIC|ADMINISTRATIVE|TECHNICAL)$"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
NAME = r"^[^<>]*\S[^<>]*$"  # not blank, no angle brackets
CONTRACT_TYPES = "^(PERMANENT|FIXED_TERM|PART_TIME|VISITING)$"


class EmployeeIn(BaseModel):
    employee_number: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    first_name: str = Field(min_length=1, max_length=80, pattern=NAME)
    last_name: str = Field(min_length=1, max_length=80, pattern=NAME)
    email: str | None = Field(default=None, max_length=150, pattern=EMAIL)
    category: str = Field(pattern=CATEGORIES)
    department_id: int
    hire_date: date | None = None
    national_id: str | None = Field(default=None, min_length=4, max_length=40)
    date_of_birth: date | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=300)
    bank_account: str | None = Field(default=None, max_length=60)


class EmployeePatch(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=80, pattern=NAME)
    last_name: str | None = Field(default=None, min_length=1, max_length=80, pattern=NAME)
    email: str | None = Field(default=None, max_length=150, pattern=EMAIL)
    category: str | None = Field(default=None, pattern=CATEGORIES)
    department_id: int | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|ON_LEAVE|SUSPENDED|TERMINATED)$")
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=300)
    bank_account: str | None = Field(default=None, max_length=60)


class ContractIn(BaseModel):
    contract_type: str = Field(pattern=CONTRACT_TYPES)
    position_title: str | None = Field(default=None, max_length=100)
    start_date: date
    end_date: date | None = None


class ContractPatch(BaseModel):
    position_title: str | None = Field(default=None, max_length=100)
    end_date: date | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|ENDED|TERMINATED)$")


def employee_out(e: Employee, perms: set[str]) -> dict:
    out = {"id": e.id, "employee_number": e.employee_number, "first_name": e.first_name,
           "last_name": e.last_name, "email": e.email, "category": e.category,
           "department_id": e.department_id, "status": e.status,
           "hire_date": e.hire_date.isoformat() if e.hire_date else None}
    if "employee:read_pii" in perms:
        out.update(national_id=e.national_id, date_of_birth=e.date_of_birth, phone=e.phone,
                   address=e.address)
    if "employee:read_bank" in perms:
        out["bank_account"] = e.bank_account
    return out


@router.post("/employees", status_code=201)
def create_employee(body: EmployeeIn, request: Request, actor=Depends(require_permission("employee:create")),
                    db: Session = Depends(get_db)):
    dept = db.get(Department, body.department_id)
    if dept is None or not dept.is_active:
        raise HTTPException(422, "Unknown or inactive department")
    data = body.model_dump()
    if data["date_of_birth"] is not None:
        data["date_of_birth"] = data["date_of_birth"].isoformat()
    e = Employee(**data, created_by=actor.id,
                 national_id_hash=blind_index(body.national_id, "national_id") if body.national_id else None)
    db.add(e)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Employee number or national ID already exists")
    record_event(db, e.id, "HIRED", actor, effective=body.hire_date,
                 details={"department": dept.code, "category": e.category})
    audit(db, "employee.create", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=e.id, signed=True)
    db.commit()
    return employee_out(e, user_permissions(actor))


@router.get("/employees")
def list_employees(limit: int = 100, offset: int = 0, actor=Depends(require_permission("employee:read")),
                   db: Session = Depends(get_db)):
    perms = user_permissions(actor)
    rows = db.query(Employee).order_by(Employee.id).offset(max(offset, 0)).limit(min(max(limit, 1), 200))
    return [employee_out(e, perms) for e in rows]


@router.get("/employees/{emp_id}")
def get_employee(emp_id: int, request: Request, actor=Depends(require_permission("employee:read")),
                 db: Session = Depends(get_db)):
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "Not found")
    perms = user_permissions(actor)
    if perms & {"employee:read_pii", "employee:read_bank"}:  # record who looked at decrypted personal data
        audit(db, "employee.read_sensitive", "SUCCESS", user=actor, request=request,
              resource_type="employee", resource_id=e.id)
        db.commit()
    return employee_out(e, perms)


@router.patch("/employees/{emp_id}")
def update_employee(emp_id: int, body: EmployeePatch, request: Request,
                    actor=Depends(require_permission("employee:update")), db: Session = Depends(get_db)):
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "Not found")
    changes = body.model_dump(exclude_unset=True)
    if "department_id" in changes and db.get(Department, changes["department_id"]) is None:
        raise HTTPException(422, "Unknown department")
    for k in ("first_name", "last_name", "category", "department_id", "status"):
        if k in changes and changes[k] is None:
            raise HTTPException(422, f"{k} cannot be empty")
    if changes.get("status") == "TERMINATED" and e.status != "TERMINATED":
        raise HTTPException(409, "Use offboarding to terminate an employee (it also ends contracts and access)")
    tracked = {"department_id": "DEPARTMENT_CHANGE", "status": "STATUS_CHANGE", "category": "CATEGORY_CHANGE"}
    for k, ev in tracked.items():
        if k in changes and changes[k] != getattr(e, k):
            old, new = getattr(e, k), changes[k]
            if k == "department_id":
                old, new = dept_code(db, old), dept_code(db, new)
            record_event(db, e.id, ev, actor, details={"from": old, "to": new})
    for k, v in changes.items():
        setattr(e, k, v)
    audit(db, "employee.update", "SUCCESS", user=actor, request=request, resource_type="employee",
          resource_id=e.id, details={"changed": sorted(changes)}, signed=True)
    db.commit()
    return employee_out(e, user_permissions(actor))


@router.post("/employees/{emp_id}/contracts", status_code=201)
def create_contract(emp_id: int, body: ContractIn, request: Request,
                    actor=Depends(require_permission("contract:create")), db: Session = Depends(get_db)):
    if db.get(Employee, emp_id) is None:
        raise HTTPException(404, "Employee not found")
    if body.end_date and body.end_date < body.start_date:
        raise HTTPException(422, "end_date before start_date")
    c = Contract(employee_id=emp_id, created_by=actor.id, **body.model_dump())
    db.add(c)
    db.flush()
    record_event(db, emp_id, "CONTRACT_START", actor, effective=body.start_date,
                 details={"contract_id": c.id, "type": c.contract_type, "position": c.position_title})
    audit(db, "contract.create", "SUCCESS", user=actor, request=request, resource_type="contract",
          resource_id=c.id, signed=True)
    db.commit()
    return {"id": c.id, "employee_id": emp_id, "status": c.status}


@router.get("/employees/{emp_id}/contracts")
def list_contracts(emp_id: int, actor=Depends(require_permission("contract:read")),
                   db: Session = Depends(get_db)):
    if db.get(Employee, emp_id) is None:
        raise HTTPException(404, "Employee not found")
    return [{"id": c.id, "contract_type": c.contract_type, "position_title": c.position_title,
             "start_date": c.start_date.isoformat(),
             "end_date": c.end_date.isoformat() if c.end_date else None, "status": c.status}
            for c in db.query(Contract).filter_by(employee_id=emp_id).order_by(Contract.start_date)]


@router.patch("/contracts/{contract_id}")
def update_contract(contract_id: int, body: ContractPatch, request: Request,
                    actor=Depends(require_permission("contract:update")), db: Session = Depends(get_db)):
    c = db.get(Contract, contract_id)
    if c is None:
        raise HTTPException(404, "Contract not found")
    changes = body.model_dump(exclude_unset=True)
    if "status" in changes and changes["status"] is None:
        raise HTTPException(422, "status cannot be empty")
    end = changes.get("end_date", c.end_date)
    if end and end < c.start_date:
        raise HTTPException(422, "end_date before start_date")
    if changes.get("status") in ("ENDED", "TERMINATED") and c.status == "ACTIVE":
        record_event(db, c.employee_id, "CONTRACT_END", actor, effective=end or None,
                     details={"contract_id": c.id, "status": changes["status"]})
    for k, v in changes.items():
        setattr(c, k, v)
    audit(db, "contract.update", "SUCCESS", user=actor, request=request, resource_type="contract",
          resource_id=c.id, details={"changed": sorted(changes)}, signed=True)
    db.commit()
    return {"id": c.id, "employee_id": c.employee_id, "contract_type": c.contract_type,
            "position_title": c.position_title, "start_date": c.start_date.isoformat(),
            "end_date": c.end_date.isoformat() if c.end_date else None, "status": c.status}
