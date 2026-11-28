"""tools/import_employees_csv.py: mapping, validation, idempotency and payroll agreement."""
from decimal import Decimal

from app.models import AuditLog, Contract, Department, Employee, PayItem, SalaryRate
from tools.import_employees_csv import main

HEADER = ("employee_id,first_name,last_name,gender,email,phone,department,job_title,employment_type,hire_date,"
          "basic_monthly_salary_usd,monthly_allowances_usd,monthly_bonus_usd,monthly_deductions_usd,"
          "employment_status,gross_monthly_pay_usd,net_monthly_pay_usd\n")
GOOD = [
    "EMP001,Aylin,Demir,Female,aylin.demir@example.com,+90-555-010-1001,Computer Engineering,Department Chair,"
    "Full-time,2015-09-01,5600,450,300,620,Active,6350,5730",
    "EMP008,Can,Ozturk,Male,can.ozturk@example.com,+90-555-010-1008,Computer Engineering,Research Assistant,"
    "Part-time,2024-02-01,950,80,0,95,Active,1030,935",
    "EMP019,Derya,Aksoy,Female,derya.aksoy@example.com,+90-555-010-1019,Civil Engineering,Laboratory Technician,"
    "Full-time,2022-04-11,1450,140,75,165,Active,1665,1500",
]


def _csv(tmp_path, lines, name="e.csv"):
    p = tmp_path / name
    p.write_text(HEADER + "\n".join(lines) + "\n")
    return str(p)


def test_import_maps_rows_and_payroll_matches(env, tmp_path):
    assert main([_csv(tmp_path, GOOD), "--effective-from", "2026-11-01"]) == 0
    db = env.db()
    assert db.query(Employee).count() == 3
    assert {d.code for d in db.query(Department)} == {"CMPE", "CIVE"}
    e = db.query(Employee).filter_by(employee_number="EMP008").one()
    assert (e.first_name, e.category, e.status, e.phone) == ("Can", "ACADEMIC", "ACTIVE", "+90-555-010-1008")
    c = db.query(Contract).filter_by(employee_id=e.id).one()
    assert (c.contract_type, c.position_title, str(c.start_date)) == ("PART_TIME", "Research Assistant", "2024-02-01")
    assert db.query(SalaryRate).filter_by(employee_id=e.id, status="ACTIVE").one().amount == Decimal("950.00")
    assert sorted(i.kind for i in db.query(PayItem).filter_by(employee_id=e.id)) == ["ALLOWANCE", "DEDUCTION"]  # bonus 0
    tech = db.query(Employee).filter_by(employee_number="EMP019").one()
    assert tech.category == "TECHNICAL"
    assert db.query(AuditLog).filter_by(action="employee.create").count() == 3
    db.close()

    fin = env.make("fin1")
    run = fin.post("/payroll/runs", {"period_label": "2026-11", "start_date": "2026-11-01",
                                     "end_date": "2026-11-30", "idempotency_key": "csv-import-run"}).json()
    recs = {r["employee_id"]: r for r in fin.get(f"/payroll/runs/{run['id']}/records").json()}
    assert len(recs) == 3
    assert (recs[e.id]["gross"], recs[e.id]["net"]) == ("1030.00", "935.00")
    assert run["total_net"] == "8165.00"  # 5730 + 935 + 1500


def test_import_is_idempotent_and_keeps_existing_records(env, tmp_path):
    path = _csv(tmp_path, GOOD)
    assert main([path]) == 0
    db = env.db()
    before = (db.query(Employee).count(), db.query(PayItem).count(), db.query(SalaryRate).count())
    db.close()
    assert main([path]) == 0  # second run: everything skipped
    db = env.db()
    assert (db.query(Employee).count(), db.query(PayItem).count(), db.query(SalaryRate).count()) == before
    db.close()


def test_bad_rows_are_reported_and_good_rows_still_imported(env, tmp_path):
    bad = [
        GOOD[0].replace(",6350,5730", ",6350,9999"),                       # inconsistent net
        GOOD[1].replace("can.ozturk@example.com", "not-an-email"),         # invalid email
        GOOD[2].replace("Full-time", "Contractor"),                        # unknown employment type
        GOOD[2].replace("EMP019", "EMP050").replace("derya.aksoy", "x50"),  # valid
        GOOD[2].replace("EMP019", "EMP050").replace("derya.aksoy", "x51"),  # duplicate id in file
    ]
    assert main([_csv(tmp_path, bad)]) == 1
    db = env.db()
    assert [e.employee_number for e in db.query(Employee)] == ["EMP050"]
    db.close()


def test_dry_run_writes_nothing(env, tmp_path):
    assert main([_csv(tmp_path, GOOD), "--dry-run"]) == 0
    db = env.db()
    assert db.query(Employee).count() == 0 and db.query(Department).count() == 0
    db.close()
