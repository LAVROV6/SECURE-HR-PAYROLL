from decimal import Decimal

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import text

from app import crypto
from tests.conftest import add_rate
from app.models import AuditLog, PayrollRecord, PayrollRun


def _setup_employee(u, number="E001", nid="NID-12345678"):
    dept = u.admin.post("/departments", {"code": "CS" + number, "name": "Computer Science"}).json()["id"]
    r = u.hr.post("/employees", {"employee_number": number, "first_name": "Ada", "last_name": "Lovelace",
                                 "category": "ACADEMIC", "department_id": dept, "national_id": nid,
                                 "date_of_birth": "1980-01-01", "phone": "+90 555 000 0000",
                                 "address": "1 Main St", "bank_account": "ACC-99887766"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_sensitive_columns_are_ciphertext_in_database(users):
    emp = _setup_employee(users)
    assert users.fin.post(f"/employees/{emp}/salary-rates",
                          {"amount": "5000.00", "effective_from": "2026-01-01"}).status_code == 201
    db = users.db()
    row = db.execute(text("select national_id, phone, bank_account, date_of_birth from employees")).one()
    for blob, plain in zip(row, [b"NID-12345678", b"+90 555", b"ACC-99887766", b"1980-01-01"]):
        assert isinstance(blob, bytes) and plain not in blob
    raw = db.execute(text("select amount from employee_salary_rates")).scalar()
    assert b"5000" not in raw
    db.close()


def test_field_level_visibility_by_permission(users):
    emp = _setup_employee(users)
    hr_view = users.hr.get(f"/employees/{emp}").json()
    fin_view = users.fin.get(f"/employees/{emp}").json()
    assert hr_view["national_id"] == "NID-12345678" and "bank_account" not in hr_view
    assert fin_view["bank_account"] == "ACC-99887766" and "national_id" not in fin_view


def test_duplicate_national_id_detected_via_blind_index(users):
    _setup_employee(users)
    dept = users.admin.get("/departments").json()[0]["id"]
    r = users.hr.post("/employees", {"employee_number": "E002", "first_name": "B", "last_name": "C",
                                     "category": "TECHNICAL", "department_id": dept,
                                     "national_id": "NID-12345678"})
    assert r.status_code == 409


def test_tampered_ciphertext_fails_authentication():
    blob = bytearray(crypto.encrypt("secret", "employees.phone"))
    blob[-1] ^= 1
    with pytest.raises(InvalidTag):
        crypto.decrypt(bytes(blob), "employees.phone")


def test_ciphertext_not_portable_between_columns():
    blob = crypto.encrypt("secret", "employees.phone")
    with pytest.raises(InvalidTag):
        crypto.decrypt(blob, "employees.address")


def _payroll_ready(u):
    emp = _setup_employee(u)
    add_rate(u, emp, "5000.00", "2026-01-01")
    u.fin.post(f"/employees/{emp}/pay-items", {"kind": "ALLOWANCE", "name": "Housing", "amount": "300.50"})
    u.fin.post(f"/employees/{emp}/pay-items", {"kind": "BONUS", "name": "Nov", "amount": "100",
                                              "period_label": "2026-11"})
    u.fin.post(f"/employees/{emp}/pay-items", {"kind": "DEDUCTION", "name": "Loan", "amount": "250.25"})
    u.fin.post(f"/employees/{emp}/pay-items", {"kind": "BONUS", "name": "Oct", "amount": "999",
                                              "period_label": "2026-10"})
    return emp


RUN = {"period_label": "2026-11", "start_date": "2026-11-01", "end_date": "2026-11-30",
       "idempotency_key": "run-2026-11-a"}


def test_payroll_calculation(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    rec = users.fin.get(f"/payroll/runs/{run['id']}/records").json()[0]
    assert Decimal(rec["basic"]) == Decimal("5000.00")
    assert Decimal(rec["allowances"]) == Decimal("300.50")
    assert Decimal(rec["bonuses"]) == Decimal("100.00")  # Oct bonus excluded
    assert Decimal(rec["additions"]) == Decimal("400.50")
    assert Decimal(rec["gross"]) == Decimal("5400.50")  # basic + allowances + bonuses + overtime
    assert Decimal(rec["deductions"]) == Decimal("250.25")
    assert Decimal(rec["net"]) == Decimal("5150.25")  # gross - deductions
    assert run["total_net"] == "5150.25"


def test_run_creation_is_idempotent(users):
    _payroll_ready(users)
    a = users.fin.post("/payroll/runs", RUN).json()
    b = users.fin.post("/payroll/runs", RUN).json()
    assert a["id"] == b["id"]


def test_creator_cannot_approve_but_other_finance_user_can(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    assert users.fin.post(f"/payroll/runs/{run['id']}/approve").status_code == 403
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve").status_code == 200
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve").status_code == 409
    assert users.fin.post(f"/payroll/runs/{run['id']}/process").status_code == 200


def test_cannot_process_unapproved_run(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    assert users.fin.post(f"/payroll/runs/{run['id']}/process").status_code == 409


def test_failure_mid_calculation_rolls_back_everything(users, monkeypatch):
    emp = _payroll_ready(users)
    users.hr.post("/employees", {"employee_number": "E009", "first_name": "Z", "last_name": "Z",
                                 "category": "ACADEMIC", "department_id": 1})
    from app.routers import finance
    calls = {"n": 0}
    real = finance.calculate_employee

    def boom(db, e, run):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated crash")
        return real(db, e, run)
    monkeypatch.setattr(finance, "calculate_employee", boom)
    with pytest.raises(RuntimeError, match="simulated crash"):
        users.fin.request("POST", "/payroll/runs", {**RUN, "idempotency_key": "will-fail-1"})
    db = users.db()
    assert db.query(PayrollRun).count() == 0 and db.query(PayrollRecord).count() == 0
    db.close()


def test_audit_details_contain_no_amounts(users):
    emp = _payroll_ready(users)
    db = users.db()
    for row in db.query(AuditLog).filter(AuditLog.action.in_(["salary_rate.update", "allowance.create",
                                                                "employee.create"])):
        blob = str(row.details) + str(row.failure_reason)
        assert "5000" not in blob and "300.50" not in blob and "NID-" not in blob
    db.close()


def test_audit_log_is_append_only_in_orm(users):
    db = users.db()
    row = db.query(AuditLog).first()
    row.action = "tampered"
    with pytest.raises(RuntimeError):
        db.commit()
    db.rollback()
    db.delete(db.query(AuditLog).first())
    with pytest.raises(RuntimeError):
        db.commit()
    db.close()


def test_admin_can_read_audit_log_but_sees_no_salary_values(users):
    _payroll_ready(users)
    rows = users.admin.get("/audit-logs?limit=500").json()
    assert any(r["action"] == "salary_rate.update" and r["signed"] for r in rows)
    assert "5000" not in str(rows)
