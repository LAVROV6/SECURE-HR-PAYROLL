"""Permission catalogue and default role mapping (seeded into the database).

The backend enforces these codes on every route (see deps.require_permission); the frontend
only uses them to hide buttons, it is never trusted."""
ADMIN = [
    "user:create", "user:read", "user:update", "user:reset_mfa",
    "role:read", "role:update", "department:create", "department:read",
    "department:update", "audit_log:read", "settings:read", "settings:update",
]
HR = [
    "employee:create", "employee:read", "employee:update", "employee:read_pii",
    "contract:create", "contract:read", "contract:update",
    "department:read", "salary_rate:read", "attendance:read", "attendance:manage",
    "leave:read", "leave:manage", "leave:approve", "leave_type:manage", "approval:read",
]
FINANCE = [
    "employee:read", "employee:read_bank", "contract:read", "department:read",
    "salary_rate:create", "salary_rate:read", "pay_item:create", "pay_item:read", "pay_item:delete",
    "payroll_run:create", "payroll_run:read", "payroll_run:approve", "payroll_run:process",
    "payroll_run:cancel", "payslip:read", "salary_rate:approve", "approval:read", "attendance:read", "report:read", "payment:read", "payment:manage", "budget:read", "budget:manage",
]
EMPLOYEE = [  # self-service: every endpoint is scoped to the employee linked to the account
    "self:read", "self:leave", "self:clock",
]
ROLE_PERMISSIONS = {"ADMIN": ADMIN, "HR_OFFICER": HR, "FINANCE_OFFICER": FINANCE, "EMPLOYEE": EMPLOYEE}
ALL_PERMISSIONS = sorted({p for v in ROLE_PERMISSIONS.values() for p in v})
