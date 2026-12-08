from decimal import Decimal

from sqlalchemy import (JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric,
                        Index, LargeBinary, String, Table, Text, TypeDecorator, UniqueConstraint, event)
from sqlalchemy.orm import declarative_base, relationship

from .clock import utcnow  # noqa: F401  (re-exported: settings_store imports it from here)
from .crypto import decrypt, encrypt

Base = declarative_base()




class EncText(TypeDecorator):
    """Transparent AES-256-GCM column encryption."""
    impl = LargeBinary
    cache_ok = True

    def __init__(self, purpose):
        super().__init__()
        self.purpose = purpose

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(str(value), self.purpose)

    def process_result_value(self, value, dialect):
        return None if value is None else decrypt(value, self.purpose)


class EncDecimal(EncText):
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(str(Decimal(value)), self.purpose)

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(decrypt(value, self.purpose))


role_permissions = Table(
    "role_permissions", Base.metadata,
    Column("role_id", ForeignKey("roles.id"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id"), primary_key=True),
)


class Role(Base):
    __tablename__ = "roles"
    id = Column(Integer, primary_key=True)
    name = Column(String(50), unique=True, nullable=False)
    permissions = relationship("Permission", secondary=role_permissions)


class Permission(Base):
    __tablename__ = "permissions"
    id = Column(Integer, primary_key=True)
    code = Column(String(80), unique=True, nullable=False)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String(100), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    failed_count = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime)
    last_login_at = Column(DateTime)
    must_change_password = Column(Boolean, default=False, nullable=False)  # set by admin-assigned temporary passwords
    # Second factor (TOTP, RFC 6238). The secret is AES-256-GCM ciphertext (see app/mfa.py); totp_last_step is the
    # last accepted 30-second step, so a code can never be used twice.
    totp_secret = Column(LargeBinary)
    totp_enabled = Column(Boolean, default=False, nullable=False)
    totp_last_step = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    employee_id = Column(Integer, ForeignKey("employees.id", use_alter=True, name="fk_users_employee_id"),
                         unique=True)  # self-service link (EMPLOYEE role); use_alter breaks the users<->employees cycle
    role = relationship("Role")


class MfaRecoveryCode(Base):
    """Single-use recovery codes, stored only as keyed SHA-256 hashes (HMAC with a key derived from the master key)."""
    __tablename__ = "mfa_recovery_codes"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    code_hash = Column(String(255), nullable=False)
    used_at = Column(DateTime)
    created_at = Column(DateTime, default=utcnow)


class UserPublicKey(Base):
    __tablename__ = "user_public_keys"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    key_id = Column(String(64), unique=True, nullable=False)
    public_key_pem = Column(Text, nullable=False)
    device_label = Column(String(100))
    created_at = Column(DateTime, default=utcnow)
    revoked_at = Column(DateTime)


class PasswordResetRequest(Base):
    """Forgot-password request. The temporary password is stored ONLY as RSA-OAEP ciphertext made with the
    requester's public key (the server cannot decrypt it) and is wiped once the requester collects it."""
    __tablename__ = "password_reset_requests"
    id = Column(Integer, primary_key=True)
    public_id = Column(String(64), unique=True, nullable=False)  # random; the requester's handle to poll status
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    public_key_pem = Column(Text, nullable=False)
    key_fingerprint = Column(String(64), nullable=False)  # sha256 of the DER public key, checked out of band
    status = Column(String(20), nullable=False, default="PENDING")  # PENDING/APPROVED/REJECTED/COLLECTED
    encrypted_password = Column(LargeBinary)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    decided_at = Column(DateTime)
    decided_by = Column(Integer, ForeignKey("users.id"))
    user = relationship("User", foreign_keys=[user_id])


class RequestNonce(Base):
    __tablename__ = "request_nonces"
    nonce = Column(String(64), primary_key=True)
    key_id = Column(String(64), nullable=False)
    seen_at = Column(DateTime, default=utcnow, index=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    token_hash = Column(String(64), unique=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    event_time = Column(DateTime, default=utcnow, index=True)
    user_id = Column(Integer, index=True)  # no FK on purpose
    username_attempted = Column(String(100))
    role_at_time = Column(String(50))
    action = Column(String(60), nullable=False, index=True)
    resource_type = Column(String(50))
    resource_id = Column(String(64))
    result = Column(String(10), nullable=False)  # SUCCESS / FAILURE / DENIED
    failure_reason = Column(String(255))
    source_ip = Column(String(45))
    details = Column(JSON)
    signature_key_id = Column(String(64))
    request_signature = Column(Text)


@event.listens_for(AuditLog, "before_update")
@event.listens_for(AuditLog, "before_delete")
def _audit_append_only(mapper, connection, target):
    raise RuntimeError("audit_log is append-only")


class Department(Base):
    __tablename__ = "departments"
    id = Column(Integer, primary_key=True)
    code = Column(String(20), unique=True, nullable=False)
    name = Column(String(150), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)


class Employee(Base):
    __tablename__ = "employees"
    id = Column(Integer, primary_key=True)
    employee_number = Column(String(30), unique=True, nullable=False)
    first_name = Column(String(80), nullable=False)
    last_name = Column(String(80), nullable=False)
    email = Column(String(150))
    category = Column(String(20), nullable=False)  # ACADEMIC / ADMINISTRATIVE / TECHNICAL
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    status = Column(String(15), default="ACTIVE", nullable=False)
    hire_date = Column(Date)
    national_id = Column(EncText("employees.national_id"))
    national_id_hash = Column(String(64), unique=True)
    date_of_birth = Column(EncText("employees.date_of_birth"))
    phone = Column(EncText("employees.phone"))
    address = Column(EncText("employees.address"))
    bank_account = Column(EncText("employees.bank_account"))
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=utcnow)


class Contract(Base):
    __tablename__ = "employment_contracts"
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    contract_type = Column(String(30), nullable=False)
    position_title = Column(String(100))
    start_date = Column(Date, nullable=False)
    end_date = Column(Date)
    status = Column(String(15), default="ACTIVE", nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"))


class SalaryRate(Base):
    __tablename__ = "employee_salary_rates"
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    amount = Column(EncDecimal("salary_rates.amount"), nullable=False)  # monthly
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date)
    reason = Column(String(200))
    changed_by = Column(Integer, ForeignKey("users.id"))  # requested by
    status = Column(String(10), nullable=False, default="ACTIVE", server_default="ACTIVE")  # PENDING/ACTIVE/REJECTED
    approved_by = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)


class PayItem(Base):
    __tablename__ = "pay_items"
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    kind = Column(String(12), nullable=False)  # ALLOWANCE / BONUS / OVERTIME / DEDUCTION
    name = Column(String(100), nullable=False)
    amount = Column(EncDecimal("pay_items.amount"), nullable=False)
    hours = Column(EncDecimal("pay_items.hours"))  # OVERTIME only: amount = hours x hourly_rate
    hourly_rate = Column(EncDecimal("pay_items.hourly_rate"))
    period_label = Column(String(20))  # None = recurring every period
    created_by = Column(Integer, ForeignKey("users.id"))


class PayrollRun(Base):
    __tablename__ = "payment_runs"
    id = Column(Integer, primary_key=True)
    period_label = Column(String(20), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    status = Column(String(12), nullable=False)  # CALCULATED / APPROVED / PROCESSED / CANCELLED / REJECTED
    approvals_done = Column(Integer, nullable=False, default=0, server_default="0")
    approvals_required = Column(Integer, nullable=False, default=1, server_default="1")
    idempotency_key = Column(String(64), unique=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    approved_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=utcnow)
    approved_at = Column(DateTime)
    processed_at = Column(DateTime)
    total_net = Column(EncDecimal("payment_runs.total_net"))


class PayrollRecord(Base):
    __tablename__ = "payroll_records"
    __table_args__ = (UniqueConstraint("run_id", "employee_id"),)
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("payment_runs.id"), nullable=False)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), index=True)  # snapshot at calculation time
    basic = Column(EncDecimal("payroll_records.basic"), nullable=False)
    allowances = Column(EncDecimal("payroll_records.allowances"), nullable=False)
    bonuses = Column(EncDecimal("payroll_records.bonuses"), nullable=False)
    overtime = Column(EncDecimal("payroll_records.overtime"), nullable=False)
    additions = Column(EncDecimal("payroll_records.additions"), nullable=False)  # allowances+bonuses+overtime
    gross = Column(EncDecimal("payroll_records.gross"), nullable=False)  # basic + additions
    deductions = Column(EncDecimal("payroll_records.deductions"), nullable=False)
    net = Column(EncDecimal("payroll_records.net"), nullable=False)


class PayrollRecordItem(Base):
    """Snapshot of each pay item used in a payroll record, so a payslip can list its lines even if the
    item is later changed or deleted."""
    __tablename__ = "payroll_record_items"
    id = Column(Integer, primary_key=True)
    record_id = Column(Integer, ForeignKey("payroll_records.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(12), nullable=False)
    name = Column(String(100), nullable=False)
    amount = Column(EncDecimal("payroll_record_items.amount"), nullable=False)
    hours = Column(EncDecimal("payroll_record_items.hours"))
    hourly_rate = Column(EncDecimal("payroll_record_items.hourly_rate"))


class ApprovalEvent(Base):
    """Complete history of a workflow: who created, approved (at which level), rejected, cancelled,
    modified or processed something, and their comment."""
    __tablename__ = "approval_events"
    __table_args__ = (Index("ix_approval_events_entity", "entity_type", "entity_id"),)
    id = Column(Integer, primary_key=True)
    entity_type = Column(String(30), nullable=False)  # payroll_run / salary_rate / leave_request ...
    entity_id = Column(Integer, nullable=False)
    action = Column(String(20), nullable=False)  # CREATED / APPROVED / REJECTED / CANCELLED / PROCESSED / MODIFIED
    level = Column(Integer)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    comment = Column(String(500))
    created_at = Column(DateTime, default=utcnow, nullable=False)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key = Column(String(60), primary_key=True)
    value = Column(String(200), nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime, default=utcnow)


class AttendanceRecord(Base):
    """One row per employee per working day. Times are local wall-clock times in the configured time zone."""
    __tablename__ = "attendance_records"
    __table_args__ = (UniqueConstraint("employee_id", "work_date", name="uq_attendance_employee_day"),
                      Index("ix_attendance_work_date", "work_date"))
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    work_date = Column(Date, nullable=False)
    clock_in = Column(DateTime)
    clock_out = Column(DateTime)
    status = Column(String(10), nullable=False)  # PRESENT / LATE / ABSENT / ON_LEAVE
    minutes_late = Column(Integer, nullable=False, default=0)
    worked_minutes = Column(Integer, nullable=False, default=0)
    overtime_minutes = Column(Integer, nullable=False, default=0)
    source = Column(String(10), nullable=False)  # CLOCK / MANUAL / SYSTEM
    note = Column(String(200))
    recorded_by = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class LeaveType(Base):
    __tablename__ = "leave_types"
    id = Column(Integer, primary_key=True)
    code = Column(String(20), unique=True, nullable=False)
    name = Column(String(80), nullable=False)
    annual_days = Column(Numeric(5, 1), nullable=False, default=0)  # default yearly entitlement
    requires_balance = Column(Boolean, nullable=False, default=True)  # False = unlimited (e.g. unpaid)
    paid = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)


class LeaveAllocation(Base):
    """Per-employee, per-year entitlement that overrides LeaveType.annual_days."""
    __tablename__ = "leave_allocations"
    __table_args__ = (UniqueConstraint("employee_id", "leave_type_id", "year", name="uq_leave_allocation"),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    leave_type_id = Column(Integer, ForeignKey("leave_types.id"), nullable=False)
    year = Column(Integer, nullable=False)
    days = Column(Numeric(5, 1), nullable=False)
    note = Column(String(200))
    updated_by = Column(Integer, ForeignKey("users.id"))


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    __table_args__ = (Index("ix_leave_requests_employee_dates", "employee_id", "start_date"),
                      Index("ix_leave_requests_status", "status"))
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    leave_type_id = Column(Integer, ForeignKey("leave_types.id"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    days = Column(Numeric(5, 1), nullable=False)  # weekdays in the range
    reason = Column(String(300))
    status = Column(String(10), nullable=False, default="PENDING")  # PENDING/APPROVED/REJECTED/CANCELLED
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    decided_by = Column(Integer, ForeignKey("users.id"))
    decided_at = Column(DateTime)
    decision_comment = Column(String(500))
    created_at = Column(DateTime, default=utcnow, nullable=False)


class EmploymentEvent(Base):
    """Employment history: hires, transfers, status changes, contracts, on/offboarding."""
    __tablename__ = "employment_events"
    __table_args__ = (Index("ix_employment_events_employee", "employee_id", "effective_date"),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    event_type = Column(String(30), nullable=False)
    effective_date = Column(Date, nullable=False)
    details = Column(JSON)  # non-sensitive: codes and names of what changed
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=utcnow, nullable=False)


class LifecycleTask(Base):
    """Onboarding / offboarding checklist item."""
    __tablename__ = "lifecycle_tasks"
    __table_args__ = (Index("ix_lifecycle_tasks_employee", "employee_id", "process"),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    process = Column(String(12), nullable=False)  # ONBOARDING / OFFBOARDING
    title = Column(String(150), nullable=False)
    sort = Column(Integer, nullable=False, default=0)
    done_at = Column(DateTime)
    done_by = Column(Integer, ForeignKey("users.id"))
    note = Column(String(200))


class Payment(Base):
    """One bank payment per payroll record of a PROCESSED run. The amount is the record's (encrypted) net pay,
    read through the relationship, so the two can never disagree."""
    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_run_status", "run_id", "status"),)
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("payment_runs.id"), nullable=False)
    record_id = Column(Integer, ForeignKey("payroll_records.id"), nullable=False, unique=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    reference = Column(String(40), nullable=False, unique=True)  # our payment reference, sent to the bank
    status = Column(String(10), nullable=False, default="PENDING")  # PENDING / PAID / FAILED
    bank_reference = Column(String(60))  # the bank's transaction id
    paid_at = Column(DateTime)
    failure_reason = Column(String(200))
    reconciled_at = Column(DateTime)
    reconciled_by = Column(Integer, ForeignKey("users.id"))
    updated_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=utcnow, nullable=False)
    record = relationship("PayrollRecord")


class DepartmentBudget(Base):
    """Yearly payroll budget per department (organisational figure, not personal data: stored unencrypted)."""
    __tablename__ = "department_budgets"
    __table_args__ = (UniqueConstraint("department_id", "year", name="uq_department_budget_year"),)
    id = Column(Integer, primary_key=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    year = Column(Integer, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    alert_threshold_pct = Column(Integer, nullable=False, default=80)
    note = Column(String(200))
    updated_by = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
