"""Initial load of employees from a CSV file into the EXISTING tables (server console, from backend/):

    venv/bin/python -m tools.import_employees_csv FILE.csv --dry-run     # validate + report, writes nothing
    venv/bin/python -m tools.import_employees_csv FILE.csv               # import
    options: --effective-from YYYY-MM-DD   salary start date (default: first day of the current month)

Expected columns: employee_id, first_name, last_name, gender, email, phone, department, job_title,
employment_type, hire_date, basic_monthly_salary_usd, monthly_allowances_usd, monthly_bonus_usd,
monthly_deductions_usd, employment_status, gross_monthly_pay_usd, net_monthly_pay_usd

Mapping (no new tables or columns):
  employee_id -> employees.employee_number        department -> departments (created if missing)
  first/last_name, email, hire_date -> employees  phone -> employees.phone (AES-GCM encrypted)
  job_title -> contract.position_title and employees.category (Technician=TECHNICAL,
               Administrator=ADMINISTRATIVE, otherwise ACADEMIC)
  employment_type -> contract.contract_type (Full-time=PERMANENT, Part-time=PART_TIME), start = hire_date
  employment_status -> employees.status           basic salary -> employee_salary_rates (ACTIVE)
  allowances / bonus / deductions -> recurring pay_items (ALLOWANCE / BONUS / DEDUCTION); 0 = no item
  gross / net -> NOT stored (payroll calculates them); used to verify the payroll calculation
  gender -> NOT stored (the employees table has no such column)

Salary rates are stored ACTIVE as an initial data load (audit details via=csv_import, no approver);
later salary changes still go through the normal approval workflow.
Safe to run again: rows whose employee_id already exists are skipped, never changed or duplicated.
Each row is its own transaction: a bad row is reported and does not stop the others.
"""
import argparse
import csv
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from pydantic import ValidationError

from app.audit import audit
from app.db import SessionLocal
from app.models import Contract, Department, Employee, PayItem, SalaryRate
from app.routers.finance import _activate_rate, calculate_employee
from app.routers.hr import EmployeeIn
from app.routers.lifecycle import record_event

CENT = Decimal("0.01")
VIA = {"via": "csv_import"}
DEPT_CODES = {"computer engineering": "CMPE", "civil engineering": "CIVE",
              "electrical engineering": "EEE", "biomedical engineering": "BME"}
CONTRACT_TYPES = {"full-time": "PERMANENT", "part-time": "PART_TIME"}
STATUSES = {"active": "ACTIVE", "on leave": "ON_LEAVE", "suspended": "SUSPENDED", "terminated": "TERMINATED"}
MONEY = ["basic_monthly_salary_usd", "monthly_allowances_usd", "monthly_bonus_usd", "monthly_deductions_usd",
         "gross_monthly_pay_usd", "net_monthly_pay_usd"]
PAY_ITEMS = [("monthly_allowances_usd", "ALLOWANCE", "Monthly allowance"),
             ("monthly_bonus_usd", "BONUS", "Monthly bonus"),
             ("monthly_deductions_usd", "DEDUCTION", "Monthly deductions")]


def category(job_title):
    t = job_title.lower()
    if "technician" in t:
        return "TECHNICAL"
    if "administrator" in t:
        return "ADMINISTRATIVE"
    return "ACADEMIC"


def dept_code(name):
    return DEPT_CODES.get(name.lower()) or "".join(w[0] for w in name.split()).upper()[:20]


def money(v, field):
    try:
        d = Decimal(v.strip())
    except (InvalidOperation, AttributeError):
        raise ValueError(f"{field} is not a number: {v!r}")
    if d < 0 or d != d.quantize(CENT):
        raise ValueError(f"{field} must be >= 0 with at most 2 decimals: {v!r}")
    return d.quantize(CENT)


def parse_row(row):
    """Validates one CSV row with the same rules as the HR form. Returns a dict or raises ValueError."""
    m = {f: money(row.get(f, ""), f) for f in MONEY}
    if m["basic_monthly_salary_usd"] <= 0:
        raise ValueError("basic salary must be > 0")
    gross = m["basic_monthly_salary_usd"] + m["monthly_allowances_usd"] + m["monthly_bonus_usd"]
    net = gross - m["monthly_deductions_usd"]
    if gross != m["gross_monthly_pay_usd"] or net != m["net_monthly_pay_usd"]:
        raise ValueError(f"CSV totals inconsistent: computed gross {gross} / net {net}, "
                         f"file says {m['gross_monthly_pay_usd']} / {m['net_monthly_pay_usd']}")
    ctype = CONTRACT_TYPES.get(row["employment_type"].strip().lower())
    if ctype is None:
        raise ValueError(f"unknown employment_type {row['employment_type']!r}")
    status = STATUSES.get(row["employment_status"].strip().lower())
    if status is None:
        raise ValueError(f"unknown employment_status {row['employment_status']!r}")
    dept = row["department"].strip()
    if not dept:
        raise ValueError("department is empty")
    try:
        emp = EmployeeIn(employee_number=row["employee_id"].strip(), first_name=row["first_name"].strip(),
                         last_name=row["last_name"].strip(), email=row["email"].strip() or None,
                         category=category(row["job_title"]), department_id=0,
                         hire_date=row["hire_date"].strip() or None, phone=row["phone"].strip() or None)
    except ValidationError as e:
        raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    if emp.hire_date is None:
        raise ValueError("hire_date is required (it is the contract start date)")
    return {"emp": emp, "money": m, "contract_type": ctype, "status": status, "department": dept,
            "job_title": row["job_title"].strip()[:100]}


def get_or_create_department(db, name, created):
    d = db.query(Department).filter(Department.name == name).first()
    if d is None:
        code = dept_code(name)
        d = db.query(Department).filter_by(code=code).first()
        if d is not None and d.name.lower() != name.lower():
            raise ValueError(f"department code {code} already used by {d.name!r}")
    if d is None:
        d = Department(code=code, name=name)
        db.add(d)
        db.flush()
        audit(db, "department.create", "SUCCESS", resource_type="department", resource_id=d.id, details=VIA)
        created.append(f"{code} {name}")
    if not d.is_active:
        raise ValueError(f"department {name!r} is inactive")
    return d


def import_row(db, p, eff, created_depts):
    e_in, m = p["emp"], p["money"]
    d = get_or_create_department(db, p["department"], created_depts)
    data = e_in.model_dump(exclude={"department_id", "date_of_birth"})
    e = Employee(**data, department_id=d.id, status=p["status"])
    db.add(e)
    db.flush()
    record_event(db, e.id, "HIRED", None, effective=e_in.hire_date,
                 details={"department": d.code, "category": e.category, **VIA})
    audit(db, "employee.create", "SUCCESS", resource_type="employee", resource_id=e.id, details=VIA)
    c = Contract(employee_id=e.id, contract_type=p["contract_type"], position_title=p["job_title"],
                 start_date=e_in.hire_date)
    db.add(c)
    db.flush()
    record_event(db, e.id, "CONTRACT_START", None, effective=e_in.hire_date,
                 details={"contract_id": c.id, "type": c.contract_type, "position": c.position_title, **VIA})
    audit(db, "contract.create", "SUCCESS", resource_type="contract", resource_id=c.id, details=VIA)
    r = SalaryRate(employee_id=e.id, amount=m["basic_monthly_salary_usd"], effective_from=eff,
                   reason="Initial CSV import", status="ACTIVE")
    db.add(r)
    db.flush()
    _activate_rate(db, r)
    audit(db, "salary_rate.update", "SUCCESS", resource_type="employee", resource_id=e.id,
          details={"changed": ["amount", "effective_from"], "rate_id": r.id, "status": "ACTIVE", **VIA})
    for field, kind, name in PAY_ITEMS:
        if m[field] > 0:
            it = PayItem(employee_id=e.id, kind=kind, name=name, amount=m[field], period_label=None)
            db.add(it)
            db.flush()
            audit(db, f"{kind.lower()}.create", "SUCCESS", resource_type="pay_item", resource_id=it.id,
                  details={"employee_id": e.id, "kind": kind, **VIA})
    return e


def verify(db, emp, m, eff):
    """Runs the real payroll calculation for the salary's first month, without saving a run."""
    end = date(eff.year + (eff.month == 12), eff.month % 12 + 1, 1).toordinal() - 1
    run = SimpleNamespace(start_date=eff, end_date=date.fromordinal(end), period_label=f"{eff:%Y-%m}")
    calc = calculate_employee(db, emp, run)
    if calc is None:
        return "no active salary rate found by payroll"
    problems = []
    for key, field in (("basic", "basic_monthly_salary_usd"), ("allowances", "monthly_allowances_usd"),
                       ("bonuses", "monthly_bonus_usd"), ("deductions", "monthly_deductions_usd"),
                       ("gross", "gross_monthly_pay_usd"), ("net", "net_monthly_pay_usd")):
        if calc[key] != m[field]:
            problems.append(f"{key}: payroll {calc[key]} != CSV {m[field]}")
    return "; ".join(problems) or None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv_file")
    ap.add_argument("--dry-run", action="store_true", help="validate and report only; write nothing")
    ap.add_argument("--effective-from", type=date.fromisoformat, default=date.today().replace(day=1))
    a = ap.parse_args(argv)
    eff = a.effective_from

    with open(a.csv_file, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    print(f"{len(rows)} data rows in {a.csv_file}; salaries effective from {eff}"
          + ("  [DRY RUN - nothing is written]" if a.dry_run else ""))

    imported, skipped, errors, mismatches, created_depts = [], [], [], [], []
    seen = set()
    db = SessionLocal()
    for n, row in enumerate(rows, start=2):  # line 1 is the header
        num = (row.get("employee_id") or "").strip() or f"line {n}"
        try:
            p = parse_row(row)
        except (ValueError, KeyError) as e:
            errors.append(f"line {n} ({num}): {e}")
            continue
        if num in seen:
            errors.append(f"line {n} ({num}): duplicate employee_id inside the file")
            continue
        seen.add(num)
        if db.query(Employee).filter_by(employee_number=num).first():
            skipped.append(f"{num}: already exists - left unchanged")
            continue
        if p["emp"].email and db.query(Employee).filter_by(email=p["emp"].email).first():
            errors.append(f"line {n} ({num}): email {p['emp'].email} already belongs to another employee")
            continue
        if a.dry_run:
            imported.append(num)
            continue
        try:
            e = import_row(db, p, eff, created_depts)
            db.flush()
            problem = verify(db, e, p["money"], eff)
            if problem:
                raise ValueError(f"payroll check failed: {problem}")
            db.commit()
            imported.append(num)
        except Exception as ex:  # roll back only this row
            db.rollback()
            created_depts[:] = [c for c in created_depts
                                if db.query(Department).filter_by(code=c.split()[0]).first()]
            errors.append(f"line {n} ({num}): {type(ex).__name__}: {ex}")
    db.close()

    print(f"\n{'Would import' if a.dry_run else 'Imported'}: {len(imported)}")
    if created_depts:
        print("Departments created: " + ", ".join(created_depts))
    if not a.dry_run and imported:
        print("Payroll check: basic, allowances, bonus, deductions, gross and net calculated by the payroll "
              f"engine match the CSV for all {len(imported)} imported employees")
    print(f"Skipped (already present): {len(skipped)}")
    for s in skipped:
        print("  " + s)
    print(f"Errors: {len(errors)}")
    for e in errors + mismatches:
        print("  " + e)
    print("Not stored: gender (no column for it in the employees table).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
