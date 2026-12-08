from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..crypto import rsa_encrypt
from ..db import get_db
from ..deps import require_permission, user_permissions
from ..models import (AuditLog, MfaRecoveryCode, Department, Employee, PasswordResetRequest, Permission, RefreshToken, Role,
                      User, UserPublicKey)
from ..security import hash_password, password_problem

router = APIRouter(tags=["admin"])


PASSWORD = Field(min_length=8, max_length=128)


def _check_password_strength(pw: str):
    if problem := password_problem(pw):
        raise HTTPException(422, problem)


def set_temporary_password(db, u: User, pw: str):
    """Argon2id-hash an admin-assigned password, force a change at next login, unlock the account
    and end every session/signing key the user has. Caller audits and commits."""
    u.password_hash = hash_password(pw)
    u.must_change_password = True
    u.failed_count, u.locked_until = 0, None
    now = datetime.utcnow()
    for t in db.query(RefreshToken).filter_by(user_id=u.id, revoked_at=None):
        t.revoked_at = now
    for k in db.query(UserPublicKey).filter_by(user_id=u.id, revoked_at=None):
        k.revoked_at = now


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = PASSWORD
    role: str
    employee_number: str | None = Field(default=None, max_length=30)  # required for the EMPLOYEE role


class PasswordIn(BaseModel):
    password: str = PASSWORD


class ResetApproveIn(BaseModel):
    password: str = PASSWORD
    fingerprint_verified: bool = False  # admin confirmed the key fingerprint with the user out of band


class UserPatch(BaseModel):
    role: str | None = None
    is_active: bool | None = None


class RolePerms(BaseModel):
    permissions: list[str]


class DeptIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=150)


class DeptPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    is_active: bool | None = None


def _user_out(u):
    return {"id": u.id, "username": u.username, "role": u.role.name, "is_active": u.is_active,
            "employee_id": u.employee_id, "must_change_password": u.must_change_password,
            "mfa_enabled": bool(u.totp_enabled),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


@router.get("/me")
def me(user=Depends(require_permission("department:read"))):
    return {"id": user.id, "username": user.username, "role": user.role.name,
            "permissions": sorted(user_permissions(user))}


@router.post("/users", status_code=201)
def create_user(body: UserIn, request: Request, actor=Depends(require_permission("user:create")),
                db: Session = Depends(get_db)):
    role = db.query(Role).filter_by(name=body.role).first()
    if role is None:
        raise HTTPException(422, "Unknown role")
    _check_password_strength(body.password)
    employee_id = None
    if role.name == "EMPLOYEE":
        if not body.employee_number:
            raise HTTPException(422, "An EMPLOYEE account needs the employee number it belongs to")
        emp = db.query(Employee).filter_by(employee_number=body.employee_number.strip()).first()
        if emp is None or emp.status == "TERMINATED":
            raise HTTPException(422, "No active employee with that employee number")
        if db.query(User).filter_by(employee_id=emp.id).first():
            raise HTTPException(409, "That employee already has a portal account")
        employee_id = emp.id
    elif body.employee_number:
        raise HTTPException(422, "employee_number is only used for EMPLOYEE accounts")
    u = User(username=body.username, password_hash=hash_password(body.password), role_id=role.id,
             employee_id=employee_id)
    db.add(u)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Username exists")
    audit(db, "user.create", "SUCCESS", user=actor, request=request, resource_type="user",
          resource_id=u.id, details={"role": role.name}, signed=True)
    db.commit()
    return _user_out(u)


@router.get("/users")
def list_users(actor=Depends(require_permission("user:read")), db: Session = Depends(get_db)):
    return [_user_out(u) for u in db.query(User).order_by(User.id)]


@router.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, request: Request,
               actor=Depends(require_permission("user:update")), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "Not found")
    changed = []
    if body.role is not None:
        if u.id == actor.id:
            raise HTTPException(409, "You cannot change your own role")
        role = db.query(Role).filter_by(name=body.role).first()
        if role is None:
            raise HTTPException(422, "Unknown role")
        if "EMPLOYEE" in (role.name, u.role.name) and role.name != u.role.name:
            raise HTTPException(409, "Staff and employee-portal accounts cannot be converted; create a new account")
        u.role_id = role.id
        changed.append("role")
    if body.is_active is not None:
        if u.id == actor.id and body.is_active is False:
            raise HTTPException(409, "Cannot deactivate yourself")
        u.is_active = body.is_active
        changed.append("is_active")
        if not body.is_active:
            for t in db.query(RefreshToken).filter_by(user_id=u.id, revoked_at=None):
                t.revoked_at = datetime.utcnow()
    audit(db, "user.update", "SUCCESS", user=actor, request=request, resource_type="user",
          resource_id=u.id, details={"changed": changed}, signed=True)
    db.commit()
    db.refresh(u)
    return _user_out(u)


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, body: PasswordIn, request: Request,
                   actor=Depends(require_permission("user:update")), db: Session = Depends(get_db)):
    """Sets a temporary password (handed to the user out of band, must be changed at next login),
    unlocks the account and ends all of the user's sessions."""
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "Not found")
    _check_password_strength(body.password)
    set_temporary_password(db, u, body.password)
    audit(db, "user.reset_password", "SUCCESS", user=actor, request=request, resource_type="user",
          resource_id=u.id, signed=True)
    db.commit()
    return {"ok": True}


def clear_mfa(db, u: User):
    """Removes the user's second factor so they enrol again at next sign-in, and ends their sessions/keys.
    Caller audits and commits."""
    u.totp_secret, u.totp_enabled, u.totp_last_step = None, False, 0
    db.query(MfaRecoveryCode).filter_by(user_id=u.id).delete()
    now = datetime.utcnow()
    for t in db.query(RefreshToken).filter_by(user_id=u.id, revoked_at=None):
        t.revoked_at = now
    for k in db.query(UserPublicKey).filter_by(user_id=u.id, revoked_at=None):
        k.revoked_at = now


@router.post("/users/{user_id}/reset-mfa")
def reset_mfa(user_id: int, request: Request, actor=Depends(require_permission("user:reset_mfa")),
              db: Session = Depends(get_db)):
    """For a user who lost their authenticator and recovery codes. Not allowed on one's own account
    (another administrator, or tools/reset_mfa.py on the server console, must do it)."""
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "Not found")
    if u.id == actor.id:
        raise HTTPException(400, "You cannot reset your own two-factor authentication")
    clear_mfa(db, u)
    audit(db, "user.reset_mfa", "SUCCESS", user=actor, request=request, resource_type="user",
          resource_id=u.id, signed=True)
    db.commit()
    return {"ok": True}


def _reset_out(r):
    return {"id": r.id, "username": r.user.username, "status": r.status, "key_fingerprint": r.key_fingerprint,
            "created_at": r.created_at.isoformat(), "decided_at": r.decided_at.isoformat() if r.decided_at else None}


@router.get("/password-reset-requests")
def list_reset_requests(status: str = "PENDING", actor=Depends(require_permission("user:read")),
                        db: Session = Depends(get_db)):
    q = db.query(PasswordResetRequest).filter_by(status=status).order_by(PasswordResetRequest.id.desc())
    return [_reset_out(r) for r in q.limit(200)]


def _pending_request(db, req_id):
    r = db.get(PasswordResetRequest, req_id)
    if r is None:
        raise HTTPException(404, "Not found")
    if r.status != "PENDING":
        raise HTTPException(409, f"Request is already {r.status.lower()}")
    return r


@router.post("/password-reset-requests/{req_id}/approve")
def approve_reset_request(req_id: int, body: ResetApproveIn, request: Request,
                          actor=Depends(require_permission("user:update")), db: Session = Depends(get_db)):
    """Assigns a temporary password: stored as an Argon2id hash for login, and delivered to the requester
    only as RSA-OAEP ciphertext under the public key they submitted (the server keeps no plaintext)."""
    r = _pending_request(db, req_id)
    if not body.fingerprint_verified:
        raise HTTPException(422, "Confirm the key fingerprint with the user before assigning a password")
    if r.user_id == actor.id:
        raise HTTPException(409, "You cannot approve your own reset request")
    _check_password_strength(body.password)
    set_temporary_password(db, r.user, body.password)
    r.encrypted_password = rsa_encrypt(r.public_key_pem, body.password)
    r.status, r.decided_at, r.decided_by = "APPROVED", datetime.utcnow(), actor.id
    audit(db, "user.password_reset_approve", "SUCCESS", user=actor, request=request,
          resource_type="password_reset_request", resource_id=r.id,
          details={"target_user": r.user_id, "key_fingerprint": r.key_fingerprint}, signed=True)
    db.commit()
    return _reset_out(r)


@router.post("/password-reset-requests/{req_id}/reject")
def reject_reset_request(req_id: int, request: Request, actor=Depends(require_permission("user:update")),
                         db: Session = Depends(get_db)):
    r = _pending_request(db, req_id)
    r.status, r.decided_at, r.decided_by = "REJECTED", datetime.utcnow(), actor.id
    audit(db, "user.password_reset_reject", "SUCCESS", user=actor, request=request,
          resource_type="password_reset_request", resource_id=r.id, details={"target_user": r.user_id}, signed=True)
    db.commit()
    return _reset_out(r)


@router.get("/roles")
def list_roles(actor=Depends(require_permission("role:read")), db: Session = Depends(get_db)):
    return {"roles": [{"id": r.id, "name": r.name, "permissions": sorted(p.code for p in r.permissions)}
                      for r in db.query(Role).order_by(Role.id)],
            "all_permissions": sorted(p.code for p in db.query(Permission))}


@router.put("/roles/{role_id}/permissions")
def set_role_permissions(role_id: int, body: RolePerms, request: Request,
                         actor=Depends(require_permission("role:update")), db: Session = Depends(get_db)):
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "Not found")
    if role.id == actor.role_id:  # stops self-escalation and accidental self-lockout
        audit(db, "permission.assign", "DENIED", user=actor, request=request, resource_type="role",
              resource_id=role.id, failure_reason="cannot edit own role")
        db.commit()
        raise HTTPException(409, "You cannot change the permissions of your own role")
    perms = db.query(Permission).filter(Permission.code.in_(body.permissions)).all()
    if len(perms) != len(set(body.permissions)):
        raise HTTPException(422, "Unknown permission code")
    role.permissions = perms
    audit(db, "permission.assign", "SUCCESS", user=actor, request=request, resource_type="role",
          resource_id=role.id, details={"permissions": sorted(p.code for p in perms)}, signed=True)
    db.commit()
    return {"ok": True}


@router.post("/departments", status_code=201)
def create_department(body: DeptIn, request: Request, actor=Depends(require_permission("department:create")),
                      db: Session = Depends(get_db)):
    d = Department(code=body.code, name=body.name)
    db.add(d)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Department code exists")
    audit(db, "department.create", "SUCCESS", user=actor, request=request, resource_type="department",
          resource_id=d.id, signed=True)
    db.commit()
    return {"id": d.id, "code": d.code, "name": d.name, "is_active": d.is_active}


@router.patch("/departments/{dept_id}")
def update_department(dept_id: int, body: DeptPatch, request: Request,
                      actor=Depends(require_permission("department:update")), db: Session = Depends(get_db)):
    d = db.get(Department, dept_id)
    if d is None:
        raise HTTPException(404, "Not found")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in changes.items():
        setattr(d, k, v)
    audit(db, "department.update", "SUCCESS", user=actor, request=request, resource_type="department",
          resource_id=d.id, details={"changed": sorted(changes)}, signed=True)
    db.commit()
    return {"id": d.id, "code": d.code, "name": d.name, "is_active": d.is_active}


@router.get("/departments")
def list_departments(actor=Depends(require_permission("department:read")), db: Session = Depends(get_db)):
    return [{"id": d.id, "code": d.code, "name": d.name, "is_active": d.is_active}
            for d in db.query(Department).order_by(Department.code)]


@router.get("/audit-logs")
def audit_logs(request: Request, action: str | None = None, result: str | None = None, limit: int = 100,
               actor=Depends(require_permission("audit_log:read")), db: Session = Depends(get_db)):
    q = db.query(AuditLog)
    if action:
        q = q.filter(AuditLog.action == action)
    if result:
        q = q.filter(AuditLog.result == result)
    rows = q.order_by(AuditLog.id.desc()).limit(min(max(limit, 1), 500)).all()
    audit(db, "audit_log.view", "SUCCESS", user=actor, request=request)
    db.commit()
    return [{"id": r.id, "time": r.event_time.isoformat(), "user_id": r.user_id,
             "role": r.role_at_time, "username_attempted": r.username_attempted, "action": r.action, "result": r.result,
             "resource_type": r.resource_type, "resource_id": r.resource_id,
             "failure_reason": r.failure_reason, "source_ip": r.source_ip, "details": r.details,
             "signed": bool(r.request_signature)} for r in rows]
