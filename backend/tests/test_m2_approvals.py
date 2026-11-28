"""Module 2: salary-change approvals, multi-level payroll approvals, rejection, history, settings."""
from app.models import AuditLog

from .conftest import PW, add_rate
from .test_encryption_payroll import RUN, _payroll_ready, _setup_employee


def _fin3(users):
    """A third Finance officer for multi-level tests."""
    users.admin.post("/users", {"username": "fin3", "password": PW, "role": "FINANCE_OFFICER"})
    users.clock.advance()
    return users.make("fin3")


def _levels(users, n):
    assert users.admin.put("/settings/payroll.approval_levels", {"value": str(n)}).status_code == 200


# ---------- salary adjustments ----------
def test_salary_change_pending_until_second_officer_approves(users):
    emp = _setup_employee(users)
    r = users.fin.post(f"/employees/{emp}/salary-rates", {"amount": "5000", "effective_from": "2026-01-01"}).json()
    assert r["status"] == "PENDING"
    run = users.fin.post("/payroll/runs", {**RUN, "idempotency_key": "pending-rate-1"}).json()
    assert run["employees"] == 0  # pending rates are never paid
    assert users.fin.post(f"/salary-rates/{r['id']}/approve", {}).status_code == 403  # own request
    a = users.fin2.post(f"/salary-rates/{r['id']}/approve", {"comment": "ok per contract"})
    assert a.status_code == 200 and a.json()["status"] == "ACTIVE"
    assert users.fin2.post(f"/salary-rates/{r['id']}/approve", {}).status_code == 409
    h = users.fin.get(f"/salary-rates/{r['id']}/history").json()
    assert [(e["action"], e["actor"]) for e in h] == [("CREATED", "fin1"), ("APPROVED", "fin2")]
    assert h[1]["comment"] == "ok per contract"


def test_salary_change_rejected_needs_reason(users):
    emp = _setup_employee(users)
    rid = users.fin.post(f"/employees/{emp}/salary-rates", {"amount": "9000", "effective_from": "2026-01-01"}).json()["id"]
    assert users.fin2.post(f"/salary-rates/{rid}/reject", {"comment": ""}).status_code == 422
    r = users.fin2.post(f"/salary-rates/{rid}/reject", {"comment": "exceeds grade scale"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert users.fin2.post(f"/salary-rates/{rid}/approve", {}).status_code == 409
    # a new request for the same date is allowed after rejection
    assert users.fin.post(f"/employees/{emp}/salary-rates", {"amount": "5000", "effective_from": "2026-01-01"}).status_code == 201


def test_approved_raise_closes_previous_rate(users):
    emp = _setup_employee(users)
    add_rate(users, emp, "4000", "2026-01-01")
    add_rate(users, emp, "4400", "2026-09-01")
    rates = users.fin.get(f"/employees/{emp}/salary-rates").json()
    assert [(r["amount"], r["effective_to"], r["status"]) for r in rates] == [
        ("4000.00", "2026-08-31", "ACTIVE"), ("4400.00", None, "ACTIVE")]
    assert rates[0]["requested_by"] == "fin1" and rates[0]["approved_by"] == "fin2"


def test_backdated_approval_fits_between_rates(users):
    emp = _setup_employee(users)
    add_rate(users, emp, "4000", "2026-01-01")
    add_rate(users, emp, "5000", "2026-09-01")
    add_rate(users, emp, "4500", "2026-05-01")
    rates = {r["amount"]: r for r in users.fin.get(f"/employees/{emp}/salary-rates").json()}
    assert rates["4000.00"]["effective_to"] == "2026-04-30"
    assert rates["4500.00"]["effective_to"] == "2026-08-31"
    assert rates["5000.00"]["effective_to"] is None


def test_salary_approval_can_be_switched_off(users):
    assert users.admin.put("/settings/salary.approval_required", {"value": "false"}).status_code == 200
    emp = _setup_employee(users)
    assert users.fin.post(f"/employees/{emp}/salary-rates",
                          {"amount": "5000", "effective_from": "2026-01-01"}).json()["status"] == "ACTIVE"


def test_hr_cannot_approve_salary(users):
    emp = _setup_employee(users)
    rid = users.fin.post(f"/employees/{emp}/salary-rates", {"amount": "5000", "effective_from": "2026-01-01"}).json()["id"]
    assert users.hr.post(f"/salary-rates/{rid}/approve", {}).status_code == 403
    assert users.admin.post(f"/salary-rates/{rid}/approve", {}).status_code == 403


# ---------- payroll runs ----------
def test_two_level_payroll_approval_needs_two_distinct_officers(users):
    _levels(users, 2)
    fin3 = _fin3(users)
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    assert run["approvals_required"] == 2
    r = users.fin2.post(f"/payroll/runs/{run['id']}/approve", {})
    assert r.json()["status"] == "CALCULATED" and r.json()["approvals_done"] == 1
    assert users.fin.post(f"/payroll/runs/{run['id']}/process").status_code == 409  # not fully approved
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).status_code == 403  # same officer twice
    assert users.fin.post(f"/payroll/runs/{run['id']}/approve", {}).status_code == 403  # creator
    r = fin3.post(f"/payroll/runs/{run['id']}/approve", {"comment": "level 2 ok"})
    assert r.json()["status"] == "APPROVED" and r.json()["approvals_done"] == 2
    assert users.fin.post(f"/payroll/runs/{run['id']}/process").status_code == 200
    h = users.fin.get(f"/payroll/runs/{run['id']}/history").json()
    assert [(e["action"], e["level"], e["actor"]) for e in h] == [
        ("CREATED", None, "fin1"), ("APPROVED", 1, "fin2"), ("APPROVED", 2, "fin3"), ("PROCESSED", None, "fin1")]


def test_rejected_run_frees_the_period(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()
    assert users.fin.post(f"/payroll/runs/{run['id']}/reject", {"comment": "own run"}).status_code == 403
    assert users.fin2.post(f"/payroll/runs/{run['id']}/reject", {"comment": "x"}).status_code == 422
    r = users.fin2.post(f"/payroll/runs/{run['id']}/reject", {"comment": "bonus missing for E002"})
    assert r.json()["status"] == "REJECTED"
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).status_code == 409
    assert users.fin.post("/payroll/runs", {**RUN, "idempotency_key": "after-reject-1"}).status_code == 201
    h = users.fin.get(f"/payroll/runs/{run['id']}/history").json()
    assert h[-1]["action"] == "REJECTED" and h[-1]["comment"] == "bonus missing for E002"


def test_level_setting_is_captured_at_creation(users):
    _payroll_ready(users)
    run = users.fin.post("/payroll/runs", RUN).json()  # created under 1 level
    _levels(users, 3)
    assert users.fin2.post(f"/payroll/runs/{run['id']}/approve", {}).json()["status"] == "APPROVED"


def test_pending_inbox_shows_only_what_i_may_decide(users):
    emp = _payroll_ready(users)
    rid = users.fin.post(f"/employees/{emp}/salary-rates", {"amount": "6000", "effective_from": "2026-12-01"}).json()["id"]
    run = users.fin.post("/payroll/runs", RUN).json()
    mine = users.fin.get("/approvals/pending").json()
    assert mine["count"] == 0  # everything there was requested by fin1
    other = users.fin2.get("/approvals/pending").json()
    assert [r["id"] for r in other["salary_rates"]] == [rid] and other["salary_rates"][0]["current_amount"] == "5000.00"
    assert [r["id"] for r in other["payroll_runs"]] == [run["id"]] and other["count"] == 2
    hr_view = users.hr.get("/approvals/pending").json()  # HR uses the inbox for leave only
    assert hr_view["salary_rates"] == [] and hr_view["payroll_runs"] == []
    assert users.admin.get("/approvals/pending").status_code == 403


def test_settings_validation_and_rbac(users):
    s = {x["key"]: x for x in users.admin.get("/settings").json()}
    assert s["payroll.approval_levels"]["value"] == "1"
    assert users.admin.put("/settings/payroll.approval_levels", {"value": "7"}).status_code == 422
    assert users.admin.put("/settings/payroll.approval_levels", {"value": "abc"}).status_code == 422
    assert users.admin.put("/settings/salary.approval_required", {"value": "maybe"}).status_code == 422
    assert users.admin.put("/settings/no.such.key", {"value": "1"}).status_code == 404
    assert users.fin.put("/settings/payroll.approval_levels", {"value": "1"}).status_code == 403
    assert users.fin.get("/settings").status_code == 403
    _levels(users, 2)
    db = users.db()
    row = db.query(AuditLog).filter_by(action="setting.update").one()
    assert row.details == {"value": "2"} and row.request_signature
    db.close()
