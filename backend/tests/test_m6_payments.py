"""Module 6: payment tracking, references, reconciliation, bank file."""
import io

from openpyxl import load_workbook

from app.models import AuditLog

from .conftest import add_rate
from .test_encryption_payroll import RUN, _payroll_ready, _setup_employee


def _processed(u):
    run = u.fin.post("/payroll/runs", RUN).json()
    u.fin2.post(f"/payroll/runs/{run['id']}/approve", {})
    assert u.fin.post(f"/payroll/runs/{run['id']}/process").status_code == 200
    return run


def _two(users):
    a = _payroll_ready(users)
    b = _setup_employee(users, "E002", "NID-0002")
    add_rate(users, b, "3000", "2026-01-01")
    return a, b, _processed(users)


def test_processing_creates_payments_with_references(users):
    a, b, run = _two(users)
    p = users.fin.get(f"/payments?run_id={run['id']}").json()
    assert p["total"] == 2
    refs = {x["employee_id"]: x for x in p["items"]}
    assert refs[a]["reference"] == f"PAY-2026-11-R{run['id']:04d}-E{a:05d}"
    assert refs[a]["amount"] == "5150.25" and refs[a]["status"] == "PENDING"
    assert refs[a]["bank_account_masked"] == "•••• 7766"
    s = users.fin.get(f"/payroll/runs/{run['id']}/payment-summary").json()
    assert (s["count"], s["pending"], s["total"], s["outstanding"]) == (2, 2, "8150.25", "8150.25")
    slip = users.fin.get(f"/payroll/runs/{run['id']}/payslips/{a}").json()
    assert slip["payment_status"] == "PENDING" and slip["payment_reference"] == refs[a]["reference"]


def test_unprocessed_run_has_no_payments(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    assert users.fin.get(f"/payments?run_id={run['id']}").json()["total"] == 0


def test_mark_paid_failed_and_retry(users):
    a, b, run = _two(users)
    pid = users.fin.get(f"/payments?run_id={run['id']}").json()["items"][0]["id"]
    assert users.fin.post(f"/payments/{pid}/mark-paid", {"bank_reference": "x"}).status_code == 422
    assert users.fin.post(f"/payments/{pid}/mark-failed", {"reason": "IBAN closed"}).json()["status"] == "FAILED"
    r = users.fin.post(f"/payments/{pid}/mark-paid", {"bank_reference": "TRX-2026-0001"}).json()
    assert r["status"] == "PAID" and r["bank_reference"] == "TRX-2026-0001" and r["failure_reason"] is None
    assert users.fin.post(f"/payments/{pid}/mark-paid", {"bank_reference": "TRX-2"}).status_code == 409
    s = users.fin.get(f"/payroll/runs/{run['id']}/payment-summary").json()
    assert (s["paid"], s["pending"]) == (1, 1)


def test_reconciliation_matches_exact_amounts_only(users):
    a, b, run = _two(users)
    items = {x["employee_id"]: x for x in users.fin.get(f"/payments?run_id={run['id']}").json()["items"]}
    ra, rb = items[a]["reference"], items[b]["reference"]
    lines = [{"reference": ra, "amount": "5150.25", "bank_reference": "BNK-1"},
             {"reference": rb, "amount": "2999.99"},  # wrong amount
             {"reference": "PAY-NOPE", "amount": "1.00"},
             {"reference": ra, "amount": "5150.25"}]  # duplicate line
    r = users.fin.post("/payments/reconcile", {"lines": lines}).json()
    assert r["summary"] == {"matched": 1, "already_reconciled": 0, "amount_mismatch": 1, "unknown_reference": 1,
                            "duplicate_in_statement": 1}
    assert r["amount_mismatch"][0] == {"reference": rb, "expected": "3000.00", "statement": "2999.99"}
    pa = users.fin.get(f"/payments?q={ra}").json()["items"][0]
    assert (pa["status"], pa["reconciled"], pa["bank_reference"]) == ("PAID", True, "BNK-1")
    assert users.fin.get(f"/payments?q={rb}").json()["items"][0]["status"] == "PENDING"  # untouched
    again = users.fin.post("/payments/reconcile", {"lines": [{"reference": ra, "amount": "5150.25"}]}).json()
    assert again["already_reconciled"] == [ra]
    assert users.fin.post(f"/payments/{pa['id']}/mark-failed", {"reason": "oops"}).status_code == 409
    assert users.fin.post("/payments/reconcile", {"lines": []}).status_code == 422


def test_bank_file_and_rbac(users):
    a, b, run = _two(users)
    r = users.fin.get(f"/payroll/runs/{run['id']}/payments/xlsx")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(min_row=4, values_only=True))
    assert len(rows) == 2 and "ACC-99887766" in [x[2] for x in rows]
    db = users.db()
    assert db.query(AuditLog).filter_by(action="payment.bank_file").count() == 1
    db.close()
    for who in (users.hr, users.admin):
        assert who.get("/payments").status_code == 403
        assert who.post("/payments/reconcile", {"lines": [{"reference": "x", "amount": "1"}]}).status_code == 403


def test_run_list_shows_payment_progress(users):
    a, b, run = _two(users)
    pid = users.fin.get(f"/payments?run_id={run['id']}").json()["items"][0]["id"]
    users.fin.post(f"/payments/{pid}/mark-paid", {"bank_reference": "TRX-9"})
    r = [x for x in users.fin.get("/payroll/runs").json() if x["id"] == run["id"]][0]
    assert r["payments"] == {"count": 2, "paid": 1, "failed": 0}
