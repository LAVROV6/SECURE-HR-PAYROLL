"""Tests for overtime, payroll breakdown, edit/delete endpoints, admin guards and validation."""
from datetime import timedelta
from decimal import Decimal

import jwt
from sqlalchemy import text

from app.models import AuditLog, PayrollRecord, PayrollRun

from .conftest import PW, add_rate
from .test_encryption_payroll import RUN, _payroll_ready, _setup_employee
from app.clock import utcnow


def _run(u, key="k-" + "x" * 10, period="2026-11"):
    return u.fin.post("/payroll/runs", {**RUN, "period_label": period, "idempotency_key": key})


# ---------- overtime and the payroll formula ----------
def test_overtime_amount_is_hours_times_rate(users):
    emp = _setup_employee(users)
    r = users.fin.post(f"/employees/{emp}/pay-items",
                       {"kind": "OVERTIME", "name": "Exam week", "hours": "10.5", "hourly_rate": "40.00"})
    assert r.status_code == 201, r.text
    assert r.json()["amount"] == "420.00"


def test_overtime_requires_hours_and_rate(users):
    emp = _setup_employee(users)
    r = users.fin.post(f"/employees/{emp}/pay-items", {"kind": "OVERTIME", "name": "x", "amount": "50"})
    assert r.status_code == 422
    r = users.fin.post(f"/employees/{emp}/pay-items",
                       {"kind": "BONUS", "name": "x", "amount": "50", "hours": "2"})
    assert r.status_code == 422


def test_full_payroll_formula_with_overtime(users):
    emp = _payroll_ready(users)  # 5000 basic, 300.50 allowance, 100 Nov bonus, 250.25 deduction
    users.fin.post(f"/employees/{emp}/pay-items", {"kind": "OVERTIME", "name": "Nov OT", "hours": "8",
                                                   "hourly_rate": "31.25", "period_label": "2026-11"})
    users.fin.post(f"/employees/{emp}/pay-items", {"kind": "OVERTIME", "name": "Dec OT", "hours": "99",
                                                   "hourly_rate": "99", "period_label": "2026-12"})
    run = _run(users).json()
    rec = users.fin.get(f"/payroll/runs/{run['id']}/records").json()[0]
    basic, allw, bon, ot = (Decimal(rec[k]) for k in ("basic", "allowances", "bonuses", "overtime"))
    assert (basic, allw, bon, ot) == (Decimal("5000.00"), Decimal("300.50"), Decimal("100.00"), Decimal("250.00"))
    assert Decimal(rec["gross"]) == basic + allw + bon + ot == Decimal("5650.50")
    assert Decimal(rec["net"]) == Decimal(rec["gross"]) - Decimal(rec["deductions"]) == Decimal("5400.25")
    assert run["total_net"] == "5400.25" and run["employees"] == 1


def test_payroll_record_amounts_are_encrypted(users):
    _payroll_ready(users)
    _run(users)
    db = users.db()
    for col in ("basic", "gross", "net", "overtime"):
        blob = db.execute(text(f"select {col} from payroll_records")).scalar()
        assert isinstance(blob, bytes) and b"5000" not in blob and b"5150" not in blob
    db.close()


def test_employee_without_salary_rate_is_skipped(users):
    _payroll_ready(users)
    dept = users.admin.get("/departments").json()[0]["id"]
    users.hr.post("/employees", {"employee_number": "E777", "first_name": "No", "last_name": "Rate",
                                 "category": "TECHNICAL", "department_id": dept})
    assert _run(users).json()["employees"] == 1


def test_salary_rate_change_mid_history(users):
    emp = _setup_employee(users)
    add_rate(users, emp, "4000", "2026-01-01")
    add_rate(users, emp, "4500", "2026-11-01")
    rates = users.fin.get(f"/employees/{emp}/salary-rates").json()
    assert rates[0]["effective_to"] == "2026-10-31" and rates[1]["effective_to"] is None
    assert users.fin.post(f"/employees/{emp}/salary-rates",
                          {"amount": "1", "effective_from": "2026-11-01"}).status_code == 409
    rec = users.fin.get(f"/payroll/runs/{_run(users).json()['id']}/records").json()[0]
    assert rec["basic"] == "4500.00"


# ---------- run life cycle ----------
def test_duplicate_period_rejected_until_cancelled(users):
    _payroll_ready(users)
    first = _run(users, key="first-run-1").json()
    assert _run(users, key="second-run-1").status_code == 409
    assert users.fin2.post(f"/payroll/runs/{first['id']}/cancel").status_code == 200
    assert _run(users, key="third-run-1").status_code == 201


def test_only_calculated_runs_can_be_cancelled(users):
    _payroll_ready(users)
    run = _run(users).json()
    users.fin2.post(f"/payroll/runs/{run['id']}/approve")
    assert users.fin.post(f"/payroll/runs/{run['id']}/cancel").status_code == 409


def test_employee_payroll_history(users):
    emp = _payroll_ready(users)
    run = _run(users).json()
    hist = users.fin.get(f"/employees/{emp}/payroll-records").json()
    assert len(hist) == 1 and hist[0]["run_id"] == run["id"] and hist[0]["net"] == "5150.25"


def test_bad_period_label_rejected(users):
    _payroll_ready(users)
    assert _run(users, period="November").status_code == 422


# ---------- pay item delete ----------
def test_finance_can_delete_pay_item_and_hr_cannot(users):
    emp = _setup_employee(users)
    item = users.fin.post(f"/employees/{emp}/pay-items", {"kind": "BONUS", "name": "x", "amount": "10"}).json()
    assert users.hr.request("DELETE", f"/pay-items/{item['id']}").status_code == 403
    assert users.fin.request("DELETE", f"/pay-items/{item['id']}").status_code == 200
    assert users.fin.get(f"/employees/{emp}/pay-items").json() == []
    assert users.fin.request("DELETE", f"/pay-items/{item['id']}").status_code == 404


def test_deleting_item_does_not_change_past_run(users):
    emp = _payroll_ready(users)
    run = _run(users).json()
    for it in users.fin.get(f"/employees/{emp}/pay-items").json():
        users.fin.request("DELETE", f"/pay-items/{it['id']}")
    assert users.fin.get(f"/payroll/runs/{run['id']}/records").json()[0]["net"] == "5150.25"


# ---------- HR: contracts and employees ----------
def test_hr_updates_contract_finance_cannot(users):
    emp = _setup_employee(users)
    c = users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "FIXED_TERM", "start_date": "2026-01-01"}).json()
    assert users.fin.patch(f"/contracts/{c['id']}", {"status": "ENDED"}).status_code == 403
    r = users.hr.patch(f"/contracts/{c['id']}", {"status": "TERMINATED", "end_date": "2026-06-30"})
    assert r.status_code == 200 and r.json()["status"] == "TERMINATED"
    assert users.hr.patch(f"/contracts/{c['id']}", {"end_date": "2025-01-01"}).status_code == 422


def test_invalid_contract_type_rejected(users):
    emp = _setup_employee(users)
    r = users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "BOGUS", "start_date": "2026-01-01"})
    assert r.status_code == 422


def test_employee_validation(users):
    dept = users.admin.post("/departments", {"code": "D1", "name": "D"}).json()["id"]
    base = {"employee_number": "E1", "first_name": "A", "last_name": "B", "category": "ACADEMIC",
            "department_id": dept}
    assert users.hr.post("/employees", {**base, "email": "not-an-email"}).status_code == 422
    assert users.hr.post("/employees", {**base, "date_of_birth": "31/12/1990"}).status_code == 422
    assert users.hr.post("/employees", {**base, "first_name": "   "}).status_code == 422
    assert users.hr.post("/employees", {**base, "category": "CEO"}).status_code == 422
    assert users.hr.post("/employees", {**base, "department_id": 9999}).status_code == 422
    assert users.hr.post("/employees", base).status_code == 201
    assert users.hr.post("/employees", base).status_code == 409


def test_employee_update_and_audit(users):
    emp = _setup_employee(users)
    r = users.hr.patch(f"/employees/{emp}", {"status": "ON_LEAVE", "phone": "123", "last_name": "Byron"})
    assert r.status_code == 200 and r.json()["status"] == "ON_LEAVE" and r.json()["phone"] == "123"
    assert users.hr.patch(f"/employees/{emp}", {"first_name": None}).status_code == 422
    db = users.db()
    row = db.query(AuditLog).filter_by(action="employee.update").one()
    assert row.details == {"changed": ["last_name", "phone", "status"]} and row.request_signature
    db.close()


def test_viewing_pii_is_audited(users):
    emp = _setup_employee(users)
    users.hr.get(f"/employees/{emp}")
    db = users.db()
    assert db.query(AuditLog).filter_by(action="employee.read_sensitive").count() == 1
    db.close()


# ---------- admin ----------
def test_department_update_and_inactive_department(users):
    d = users.admin.post("/departments", {"code": "PHY", "name": "Physics"}).json()
    assert users.hr.patch(f"/departments/{d['id']}", {"name": "x"}).status_code == 403
    r = users.admin.patch(f"/departments/{d['id']}", {"name": "Physics & Astronomy", "is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    r = users.hr.post("/employees", {"employee_number": "P1", "first_name": "A", "last_name": "B",
                                     "category": "ACADEMIC", "department_id": d["id"]})
    assert r.status_code == 422


def test_admin_cannot_change_own_role_or_own_role_permissions(users):
    me = [u for u in users.admin.get("/users").json() if u["username"] == "admin1"][0]
    assert users.admin.patch(f"/users/{me['id']}", {"role": "HR_OFFICER"}).status_code == 409
    roles = users.admin.get("/roles").json()["roles"]
    admin_role = [r for r in roles if r["name"] == "ADMIN"][0]
    assert users.admin.put(f"/roles/{admin_role['id']}/permissions",
                           {"permissions": admin_role["permissions"] + ["payroll_run:read"]}).status_code == 409


def test_permission_change_takes_effect_immediately(users):
    roles = users.admin.get("/roles").json()["roles"]
    hr_role = [r for r in roles if r["name"] == "HR_OFFICER"][0]
    keep = [p for p in hr_role["permissions"] if p != "department:read"]
    assert users.admin.put(f"/roles/{hr_role['id']}/permissions", {"permissions": keep}).status_code == 200
    assert users.hr.get("/departments").status_code == 403
    assert users.admin.put(f"/roles/{hr_role['id']}/permissions",
                           {"permissions": keep + ["not:a_permission"]}).status_code == 422


def test_admin_creates_user_with_password_policy(users):
    assert users.admin.post("/users", {"username": "hr2", "password": "alllowercaseletters",
                                       "role": "HR_OFFICER"}).status_code == 422
    assert users.admin.post("/users", {"username": "bad name", "password": "Good-Pass-123456",
                                       "role": "HR_OFFICER"}).status_code == 422
    assert users.admin.post("/users", {"username": "hr2", "password": "Good-Pass-123456",
                                       "role": "NOPE"}).status_code == 422
    assert users.admin.post("/users", {"username": "hr2", "password": "Good-Pass-123456",
                                       "role": "HR_OFFICER"}).status_code == 201
    assert users.admin.post("/users", {"username": "hr2", "password": "Good-Pass-123456",
                                       "role": "HR_OFFICER"}).status_code == 409
    db = users.db()
    h = db.execute(text("select password_hash from users where username='hr2'")).scalar()
    assert h.startswith("$argon2id$") and "Good-Pass" not in h
    db.close()


def test_admin_password_reset_ends_sessions(users):
    uid = [u for u in users.admin.get("/users").json() if u["username"] == "hr1"][0]["id"]
    assert users.admin.post(f"/users/{uid}/reset-password", {"password": "New-Secret-Pass-42"}).status_code == 200
    assert users.hr.get("/employees").status_code == 401  # signing key revoked
    assert users.http.post("/api/v1/auth/login", json={"username": "hr1", "password": PW}).status_code == 401
    assert users.http.post("/api/v1/auth/login",
                           json={"username": "hr1", "password": "New-Secret-Pass-42"}).status_code == 200


def test_audit_log_filter_by_result(users):
    users.hr.get("/users")  # denied
    rows = users.admin.get("/audit-logs?result=DENIED").json()
    assert rows and all(r["result"] == "DENIED" for r in rows)


# ---------- tokens / misc ----------
def test_expired_access_token_rejected(users):
    from app.config import settings
    now = utcnow()
    token = jwt.encode({"sub": str(users.hr.user_id), "typ": "access", "iat": now - timedelta(minutes=30),
                        "exp": now - timedelta(minutes=15)}, settings.jwt_secret, algorithm="HS256")
    users.hr.access = token
    assert users.hr.get("/employees").status_code == 401


def test_forged_token_rejected(users):
    now = utcnow()
    users.hr.access = jwt.encode({"sub": str(users.hr.user_id), "typ": "access", "exp": now + timedelta(minutes=5)},
                                 "attacker-secret-" + "y" * 30, algorithm="HS256")
    assert users.hr.get("/employees").status_code == 401


def test_alg_none_token_rejected(users):
    users.hr.access = jwt.encode({"sub": str(users.hr.user_id), "typ": "access"}, None, algorithm="none")
    assert users.hr.get("/employees").status_code == 401


def test_login_rate_limit(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "login_rate_limit", 3)
    codes = [env.http.post("/api/v1/auth/login", json={"username": "nobody", "password": "x"}).status_code
             for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]


def test_health_endpoint(env):
    r = env.http.get("/api/v1/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": "ok"}
    assert r.headers["x-server-signature"]


def test_payroll_rollback_leaves_no_partial_records(users, monkeypatch):
    """Second variant of the rollback test: the failure happens while writing a record."""
    _payroll_ready(users)
    dept = users.admin.get("/departments").json()[0]["id"]
    e2 = users.hr.post("/employees", {"employee_number": "E5", "first_name": "A", "last_name": "B",
                                      "category": "ACADEMIC", "department_id": dept}).json()["id"]
    add_rate(users, e2, "1000", "2026-01-01")
    from app.routers import finance
    real = finance.PayrollRecord

    def broken(**kw):
        if kw["employee_id"] == e2:
            raise ValueError("disk full")
        return real(**kw)
    monkeypatch.setattr(finance, "PayrollRecord", broken)
    try:
        _run(users, key="boom-run-1")
    except ValueError:
        pass
    db = users.db()
    assert db.query(PayrollRun).count() == 0 and db.query(PayrollRecord).count() == 0
    db.close()
