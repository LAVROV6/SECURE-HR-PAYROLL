import pytest

from app.main import app
from app.models import AuditLog

PUBLIC = {"/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/server-key",
          "/api/v1/auth/refresh", "/api/v1/auth/logout",
          "/api/v1/auth/mfa/setup", "/api/v1/auth/mfa/verify",  # second factor: pre-session, needs the factor-1 token
          "/api/v1/auth/keys", "/api/v1/auth/keys/{key_id}/revoke",
          # forgot password is pre-login by nature; change-password must work while must_change_password blocks
          # every permission-checked route (it still requires a signed request)
          "/api/v1/auth/password-reset", "/api/v1/auth/password-reset/status", "/api/v1/auth/change-password"}


def _perm_of(route):
    for d in route.dependant.dependencies:
        if hasattr(d.call, "_permission"):
            return d.call._permission
    return None


def all_api_routes():
    """(full_path, route) for every endpoint. Walks the routers directly because newer FastAPI versions
    wrap included routers, so app.routes alone would only show the top-level /health route."""
    from app.main import ROUTERS
    out = [(r.path, r) for r in app.routes if getattr(r, "path", "").startswith("/api/v1")]
    for router in ROUTERS:
        out += [("/api/v1" + r.path, r) for r in router.routes]
    return out


def test_every_route_declares_a_permission():
    routes = all_api_routes()
    assert len(routes) >= 40  # guards against the walk silently finding nothing
    missing = [p for p, r in routes if p not in PUBLIC and _perm_of(r) is None]
    assert missing == []


FORBIDDEN = [
    ("hr", "GET", "/users"), ("hr", "GET", "/audit-logs"), ("hr", "GET", "/payroll/runs"),
    ("hr", "POST", "/employees/1/salary-rates"), ("hr", "POST", "/payroll/runs"),
    ("fin", "POST", "/employees"), ("fin", "GET", "/users"), ("fin", "GET", "/audit-logs"),
    ("fin", "POST", "/employees/1/contracts"),
    ("admin", "GET", "/employees"), ("admin", "GET", "/payroll/runs"),
    ("admin", "GET", "/employees/1/salary-rates"), ("admin", "POST", "/payroll/runs"),
    ("admin", "POST", "/employees"),
]


@pytest.mark.parametrize("who,method,path", FORBIDDEN)
def test_forbidden_cells_return_403(users, who, method, path):
    c = getattr(users, who)
    body = {} if method == "POST" else None
    r = c.request(method, path, body)
    assert r.status_code == 403


def test_denied_requests_are_audited(users):
    users.hr.get("/users")
    db = users.db()
    row = db.query(AuditLog).filter_by(action="access.denied").one()
    assert row.role_at_time == "HR_OFFICER" and row.result == "DENIED"
    db.close()


def test_unauthenticated_gets_401(users):
    assert users.http.get("/api/v1/employees").status_code == 401


def test_role_cannot_be_escalated_via_body(users):
    r = users.hr.post("/users", {"username": "x", "password": "Another-Long-Pass-7", "role": "ADMIN"})
    assert r.status_code == 403
    r = users.hr.patch("/users/2", {"role": "ADMIN"})
    assert r.status_code == 403


def test_deactivated_user_loses_access(users):
    uid = [u for u in users.admin.get("/users").json() if u["username"] == "hr1"][0]["id"]
    assert users.admin.patch(f"/users/{uid}", {"is_active": False}).status_code == 200
    assert users.hr.get("/departments").status_code == 401


def test_sql_injection_strings_are_inert(users):
    users.admin.post("/departments", {"code": "CS", "name": "CS"})
    r = users.hr.get("/employees?limit=1%3BDROP%20TABLE%20employees")
    assert r.status_code == 422
    r = users.admin.post("/departments", {"code": "X';DROP TABLE u;--", "name": "n"})
    assert r.status_code == 201
    assert users.admin.get("/users").status_code == 200


def test_every_protected_endpoint_enforces_auth_signature_and_role(users):
    """Generic check over ALL endpoints, so a new route cannot forget authorization:
    no token -> 401; valid token but unsigned -> 401; signed by a role lacking the permission -> 403."""
    from app.permissions import ROLE_PERMISSIONS
    from .conftest import make_employee_user
    from .test_encryption_payroll import _setup_employee
    clients = {"ADMIN": users.admin, "HR_OFFICER": users.hr, "FINANCE_OFFICER": users.fin,
               "EMPLOYEE": make_employee_user(users, _setup_employee(users))}
    checked = 0
    for path, route in all_api_routes():
        perm = _perm_of(route)
        if perm is None:
            continue
        concrete = path.replace("/api/v1", "", 1)
        for name in ("{user_id}", "{role_id}", "{dept_id}", "{emp_id}", "{contract_id}", "{item_id}", "{run_id}"):
            concrete = concrete.replace(name, "1")
        for method in route.methods:
            body = {} if method in ("POST", "PUT", "PATCH") else None
            assert users.http.request(method, path.replace("{", "").replace("}", "")).status_code == 401, path
            unsigned = users.http.request(method, "/api/v1" + concrete, json=body,
                                          headers={"Authorization": f"Bearer {users.hr.access}"})
            assert unsigned.status_code == 401, (method, path, "unsigned")
            for role, client in clients.items():
                if perm not in ROLE_PERMISSIONS[role]:
                    r = client.request(method, concrete, body)
                    assert r.status_code == 403, (method, path, role, r.status_code)
                    checked += 1
    assert checked >= 150
