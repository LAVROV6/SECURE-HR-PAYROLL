"""Module 1: payslips (JSON + PDF) and salary history."""
from tests.conftest import add_rate
from app.models import AuditLog

from .test_encryption_payroll import RUN, _payroll_ready, _setup_employee


def _run(u):
    return u.fin.post("/payroll/runs", RUN).json()


def test_payslip_lists_snapshot_items_and_totals(users):
    emp = _payroll_ready(users)
    run = _run(users)
    p = users.fin.get(f"/payroll/runs/{run['id']}/payslips/{emp}").json()
    assert p["net"] == "5150.25" and p["gross"] == "5400.50" and p["basic"] == "5000.00"
    names = {(i["kind"], i["name"]) for i in p["items"]}
    assert names == {("ALLOWANCE", "Housing"), ("BONUS", "Nov"), ("DEDUCTION", "Loan")}  # Oct bonus excluded
    assert p["employee"]["bank_account_masked"] == "•••• 7766"
    assert p["run_status"] == "CALCULATED" and p["payslip_number"].startswith("PS-2026-11-")


def test_payslip_items_survive_item_deletion(users):
    emp = _payroll_ready(users)
    run = _run(users)
    for it in users.fin.get(f"/employees/{emp}/pay-items").json():
        users.fin.request("DELETE", f"/pay-items/{it['id']}")
    assert len(users.fin.get(f"/payroll/runs/{run['id']}/payslips/{emp}").json()["items"]) == 3


def test_payslip_pdf_unicode_and_audited(users):
    dept = users.admin.post("/departments", {"code": "TR", "name": "Türkçe Bölümü"}).json()["id"]
    emp = users.hr.post("/employees", {"employee_number": "E-ŞG", "first_name": "Şahin", "last_name": "Güneş",
                                       "category": "ACADEMIC", "department_id": dept}).json()
    assert emp.get("id") is None  # employee_number must be ASCII letters/digits
    emp = users.hr.post("/employees", {"employee_number": "E77", "first_name": "Şahin", "last_name": "Güneş",
                                       "category": "ACADEMIC", "department_id": dept}).json()["id"]
    add_rate(users, emp, "1000", "2026-01-01")
    users.fin.post(f"/employees/{emp}/pay-items", {"kind": "OVERTIME", "name": "Fazla mesai", "hours": "2",
                                                   "hourly_rate": "10"})
    run = _run(users)
    r = users.fin.get(f"/payroll/runs/{run['id']}/payslips/{emp}/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content[:5] == b"%PDF-" and len(r.content) > 5000
    assert "payslip_2026-11_E77.pdf" in r.headers["content-disposition"]
    db = users.db()
    assert db.query(AuditLog).filter_by(action="payslip.download", resource_id=f"{run['id']}/{emp}").count() == 1
    db.close()


def test_payslip_permissions_and_not_found(users):
    emp = _payroll_ready(users)
    run = _run(users)
    assert users.hr.get(f"/payroll/runs/{run['id']}/payslips/{emp}").status_code == 403
    assert users.admin.get(f"/payroll/runs/{run['id']}/payslips/{emp}/pdf").status_code == 403
    assert users.fin.get(f"/payroll/runs/{run['id']}/payslips/9999").status_code == 404
    assert users.fin.get(f"/payroll/runs/9999/payslips/{emp}").status_code == 404


def test_salary_history_shows_changes(users):
    emp = _setup_employee(users)
    add_rate(users, emp, "4000", "2026-01-01", reason="hire")
    add_rate(users, emp, "4500", "2026-07-01", reason="promotion")
    h = users.fin.get(f"/employees/{emp}/salary-history").json()
    assert [x["amount"] for x in h] == ["4000.00", "4500.00"]
    assert h[0]["change"] is None and h[1]["change"] == {"amount": "500.00", "percent": "12.50"}
    assert h[1]["changed_by"] == "fin1" and h[0]["effective_to"] == "2026-06-30"
    assert users.hr.get(f"/employees/{emp}/salary-history").status_code == 200  # HR has salary_rate:read
    assert users.admin.get(f"/employees/{emp}/salary-history").status_code == 403
    assert users.fin.get("/employees/999/salary-history").status_code == 404


def test_payslip_position_comes_from_contract_in_force(users):
    emp = _payroll_ready(users)
    users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "PERMANENT", "position_title": "Lecturer",
                                                  "start_date": "2026-01-01"})
    users.hr.post(f"/employees/{emp}/contracts", {"contract_type": "FIXED_TERM", "position_title": "Invigilator",
                                                  "start_date": "2026-02-01", "end_date": "2026-06-30"})
    run = _run(users)
    assert users.fin.get(f"/payroll/runs/{run['id']}/payslips/{emp}").json()["employee"]["position"] == "Lecturer"
