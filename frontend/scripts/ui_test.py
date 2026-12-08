"""Drives the real React UI in headless Chromium against the real backend.

Needs: a FRESH database containing admin1, hr1, fin1, fin2 with password $PW
(backend/tools/create_test_users.py), the backend running, and the frontend at $BASE.
Usage:  BASE=http://127.0.0.1:5173 PW='...' SHOTS=../docs/screenshots ../backend/venv/bin/python scripts/ui_test.py
"""
import base64
import hashlib
import hmac
import os
import re
import struct
import time

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:5173")
PW = os.environ["PW"]
SHOTS = os.environ.get("SHOTS", "/tmp/shots")
os.makedirs(SHOTS, exist_ok=True)
passed = 0


def ok(msg):
    global passed
    passed += 1
    print(f"PASS {passed}. {msg}", flush=True)


TOTP = {}  # username -> [base32 secret, last step used] (the server accepts each code only once)
RECOVERY = {}  # username -> recovery codes shown at enrolment


def totp_code(user):
    """RFC 6238 code for the next unused 30-second step (the server allows +/- 1 step of drift)."""
    secret, last = TOTP[user]
    now = int(time.time()) // 30
    step = max(now, last + 1)
    if step > now + 1:  # both usable steps already spent: wait for the next period
        time.sleep(30 - time.time() % 30 + 0.5)
        now = int(time.time()) // 30
        step = max(now, last + 1)
    TOTP[user][1] = step
    key = base64.b32decode(secret)
    d = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = d[-1] & 0x0F
    return str((struct.unpack(">I", d[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000).zfill(6)


def password_step(page, user, password=PW):
    page.goto(BASE)
    page.get_by_label("Username").fill(user)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    nxt = page.get_by_label(re.compile("Authentication code|Recovery code"))
    nxt.or_(page.get_by_role("alert")).first.wait_for()
    if not nxt.count():
        raise AssertionError(f"password step for {user} failed: {page.get_by_role('alert').inner_text()}")


def login(page, user, password=PW):
    """Password, then the second factor; enrols the authenticator on the account's first sign-in."""
    password_step(page, user, password)
    if page.get_by_test_id("totp-secret").count() or page.get_by_text("Set up two-factor authentication").count():
        TOTP[user] = [page.get_by_test_id("totp-secret").inner_text().strip(), 0]
    page.get_by_label("Authentication code").fill(totp_code(user))
    page.get_by_role("button", name="Verify").click()
    codes = page.get_by_test_id("recovery-codes")
    out = page.get_by_role("button", name="Sign out").or_(codes)
    out.first.wait_for()
    if codes.count():
        RECOVERY[user] = codes.inner_text().split()
        page.get_by_role("button", name=re.compile("I have saved them")).click()
    page.get_by_role("button", name="Sign out").wait_for()


def logout(page):
    page.get_by_role("button", name="Sign out").click()
    page.get_by_role("button", name="Sign in").wait_for()


def tab(page, name):
    page.locator("nav.tabs").get_by_role("button", name=name, exact=True).click()


def confirm(page, name, nth=0):
    """ConfirmButton: first click arms it, second click (same element) confirms."""
    b = page.get_by_role("button", name=name).nth(nth)
    b.click()
    page.get_by_role("button", name=re.compile("Click again")).first.click()


def notice(page, text):
    expect(page.locator(".notice.ok").filter(has_text=text).first).to_be_visible()


_page_for_failure = []


class _ShotOnFailure:
    """Keeps a picture of the page at the moment a check fails (exits before the browser closes)."""
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type and _page_for_failure:
            try:
                _page_for_failure[0].screenshot(path=f"{SHOTS}/FAILED.png", full_page=True)
                print(f"screenshot of the failure: {SHOTS}/FAILED.png", flush=True)
            except Exception:
                pass
        return False


with sync_playwright() as p, _ShotOnFailure():
    b = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)  # default: Playwright's Chromium
    page = b.new_page(viewport={"width": 1366, "height": 900})
    _page_for_failure.append(page)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # 4xx responses are expected in negative tests; anything else in the console is a defect
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and not re.search(r"status of 4\d\d", m.text) else None)

    # ---------------- login errors ----------------
    page.goto(BASE)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("Enter your username and password")
    page.get_by_label("Username").fill("hr1")
    page.get_by_label("Password").fill("wrong-password-1")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid credentials")
    ok("login form: empty fields and wrong password give clear, generic errors")

    # ---------------- two-factor authentication ----------------
    password_step(page, "admin1")
    expect(page.get_by_text("Set up two-factor authentication")).to_be_visible()
    expect(page.get_by_alt_text("QR code for the authenticator app")).to_be_visible()
    TOTP["admin1"] = [page.get_by_test_id("totp-secret").inner_text().strip(), 0]
    page.screenshot(path=f"{SHOTS}/0_2fa_enrolment.png", full_page=True)
    page.get_by_label("Authentication code").fill("000000" if totp_code("admin1") != "000000" else "111111")
    TOTP["admin1"][1] = 0  # that code was never accepted
    page.get_by_role("button", name="Verify").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid code")
    page.get_by_label("Authentication code").fill(totp_code("admin1"))
    page.get_by_role("button", name="Verify").click()
    expect(page.get_by_test_id("recovery-codes")).to_be_visible()
    RECOVERY["admin1"] = page.get_by_test_id("recovery-codes").inner_text().split()
    assert len(RECOVERY["admin1"]) == 8
    page.get_by_role("button", name=re.compile("I have saved them")).click()
    expect(page.locator(".brand small")).to_have_text("Administration")
    logout(page)
    ok("2FA: password alone is not enough; first sign-in enrols the authenticator (QR + key), "
       "a wrong code is refused, 8 recovery codes are shown once")
    password_step(page, "admin1")
    page.get_by_role("button", name=re.compile("Use a recovery code")).click()
    page.get_by_label("Recovery code").fill(RECOVERY["admin1"][0])
    page.get_by_role("button", name="Verify").click()
    page.get_by_role("button", name="Sign out").wait_for()
    logout(page)
    password_step(page, "admin1")
    page.get_by_role("button", name=re.compile("Use a recovery code")).click()
    page.get_by_label("Recovery code").fill(RECOVERY["admin1"][0])
    page.get_by_role("button", name="Verify").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid code")
    page.screenshot(path=f"{SHOTS}/0_2fa_code.png", full_page=True)
    ok("2FA: a recovery code signs in once and is refused the second time")

    # ---------------- admin ----------------
    login(page, "admin1")
    expect(page.locator(".brand small")).to_have_text("Administration")
    ok("admin: password + authenticator code opens the admin dashboard")
    tab(page, "Departments")
    for code, name in [("CS", "Computer Science"), ("MATH", "Mathematics")]:
        page.get_by_label("Code").fill(code)
        page.get_by_label("Name").fill(name)
        page.get_by_role("button", name="Add", exact=True).click()
        notice(page, "Department created")
        expect(page.get_by_role("cell", name=name, exact=True)).to_be_visible()
    page.get_by_role("row", name=re.compile("MATH")).get_by_role("button", name="Rename").click()
    page.get_by_label("New name").fill("Mathematics & Statistics")
    page.get_by_role("button", name="Save", exact=True).click()
    notice(page, "Department renamed")
    expect(page.get_by_role("cell", name="Mathematics & Statistics", exact=True)).to_be_visible()
    expect(page.get_by_label("New name")).to_have_count(0)
    page.get_by_label("Code").fill("CS")
    page.get_by_label("Name").fill("Duplicate")
    page.get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Department code exists")
    ok("admin: creates and renames departments; duplicate code shows a readable error")

    tab(page, "Users")
    page.get_by_label("Username").fill("hr2")
    page.get_by_label("Initial password").fill("short")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("alert")).to_contain_text("At least 8 characters")
    page.get_by_label("Initial password").fill("Second-HR-Pass-2026")
    page.get_by_role("button", name="Create").click()
    notice(page, "User hr2 created")
    page.get_by_label("Role of hr2").select_option("FINANCE_OFFICER")
    notice(page, "hr2 is now FINANCE_OFFICER")
    page.get_by_role("row", name=re.compile("hr2")).get_by_role("button", name="Deactivate").click()
    notice(page, "hr2 deactivated")
    expect(page.get_by_role("row", name=re.compile("hr2")).get_by_role("button", name="Activate")).to_be_visible()
    page.get_by_label("Username").fill("hr2b")
    page.get_by_label("Initial password").fill("Leave-Approver-2026")
    page.get_by_role("button", name="Create").click()
    notice(page, "User hr2b created")
    ok("admin: password policy enforced in the form; creates users, changes role, deactivates")

    tab(page, "Roles & permissions")
    expect(page.get_by_text("This is your own role")).to_be_visible()
    page.get_by_label("Role to edit").select_option(label="HR_OFFICER")
    expect(page.get_by_text("payroll_run:approve")).to_be_visible()
    ok("admin: permission matrix visible; own role is locked against editing")

    tab(page, "Settings")
    page.get_by_label("payroll.approval_levels").fill("9")
    page.get_by_role("row", name=re.compile("payroll.approval_levels")).get_by_role("button", name="Save").click()
    expect(page.get_by_role("alert")).to_contain_text("between 1 and 3")
    page.get_by_label("payroll.approval_levels").fill("1")
    ok("admin: settings page validates policy values on the server")

    tab(page, "Audit log")
    expect(page.get_by_role("cell", name="department.create").first).to_be_visible()
    page.get_by_label("Result").select_option("FAILURE")
    expect(page.get_by_role("cell", name="auth.login").first).to_be_visible()
    expect(page.get_by_role("cell", name="SUCCESS")).to_have_count(0)
    page.screenshot(path=f"{SHOTS}/2_admin_audit.png", full_page=True)
    tab(page, "Overview")
    expect(page.get_by_text("Latest failures and denials")).to_be_visible()
    page.screenshot(path=f"{SHOTS}/1_admin_overview.png", full_page=True)
    ok("admin: audit log lists events and filters by result; overview shows counts")
    logout(page)

    # ---------------- HR ----------------
    login(page, "hr1")
    expect(page.locator(".brand small")).to_have_text("Human Resources")
    nav = page.locator("nav.tabs").inner_text()
    assert "Audit log" not in nav and "Payroll runs" not in nav and "Users" not in nav
    tab(page, "Employees")
    page.get_by_role("button", name="Register").click()
    expect(page.get_by_role("alert")).to_contain_text("Employee no.")
    page.get_by_label("Employee no.").fill("E100")
    page.get_by_label("First name").fill("Ada")
    page.get_by_label("Last name").fill("Lovelace")
    page.get_by_label("Department").first.select_option(label="CS – Computer Science")
    page.get_by_label("Email", exact=True).fill("not-an-email")
    page.get_by_role("button", name="Register").click()
    expect(page.get_by_role("alert")).to_contain_text("Email address is not valid")
    page.get_by_label("Email", exact=True).fill("ada@uni.example")
    page.get_by_label("National ID").fill("NID-777")
    page.get_by_label("Bank account").fill("ACC-555")
    page.get_by_role("button", name="Register").click()
    notice(page, "Employee E100 registered")
    expect(page.get_by_role("cell", name="NID-777")).to_be_visible()
    assert "ACC-555" not in page.content()
    for no, first in [("E101", "Alan"), ("E102", "Grace")]:
        page.get_by_label("Employee no.").fill(no)
        page.get_by_label("First name").fill(first)
        page.get_by_label("Last name").fill("Test")
        page.get_by_label("Department").first.select_option(label="CS – Computer Science")
        page.get_by_role("button", name="Register").click()
        notice(page, f"Employee {no} registered")
    ok("hr: form validation; registers employees; sees national ID but never the bank account")

    page.get_by_role("row", name=re.compile("E102")).get_by_role("button", name="Edit").click()
    page.get_by_label("Status").first.select_option("ON_LEAVE")
    page.get_by_label("Phone").fill("+90 555 123 4567")
    page.get_by_role("button", name="Save changes").click()
    notice(page, "Employee updated")
    expect(page.get_by_role("row", name=re.compile("E102")).get_by_role("cell", name="ON_LEAVE")).to_be_visible()
    page.get_by_role("row", name=re.compile("E100")).get_by_role("button", name="View").click()
    expect(page.get_by_role("cell", name="ada@uni.example").first).to_be_visible()
    page.get_by_role("button", name="Start onboarding").click()
    notice(page, "Onboarding checklist created")
    page.get_by_label("Done: Employment contract signed").click()
    notice(page, "done")
    expect(page.get_by_label("Done: Employment contract signed")).to_be_checked()
    expect(page.get_by_text("1/5 done")).to_be_visible()
    expect(page.get_by_role("cell", name="Hired")).to_be_visible()
    page.get_by_label("Search").fill("grace")
    expect(page.get_by_role("cell", name="E101")).to_have_count(0)
    page.screenshot(path=f"{SHOTS}/3_hr_employees.png", full_page=True)
    ok("hr: edits employee status/phone, views a record, search filters the table")

    tab(page, "Contracts")
    page.get_by_label("Employee").select_option(label="E100 – Ada Lovelace")
    page.get_by_label("Position").fill("Lecturer")
    page.get_by_label("Start").fill("2026-01-01")
    page.get_by_role("button", name="Add contract").click()
    notice(page, "Contract created")
    page.get_by_label("Type").select_option("FIXED_TERM")
    page.get_by_label("Position").fill("Exam invigilator")
    page.get_by_label("Start").fill("2026-02-01")
    page.get_by_role("button", name="Add contract").click()
    notice(page, "Contract created")
    page.get_by_role("row", name=re.compile("Exam invigilator")).get_by_role("button", name="End").click()
    page.get_by_label(re.compile("End date for contract")).fill("2026-06-30")
    page.get_by_role("button", name="End contract").click()
    notice(page, "Contract ended")
    expect(page.get_by_role("row", name=re.compile("Exam invigilator")).get_by_role("cell", name="ENDED")).to_be_visible()
    ok("hr: adds two contracts and ends one with an end date")

    tab(page, "Attendance")
    page.get_by_label("Employee").nth(0).select_option(label="E100 – Ada Lovelace")
    page.get_by_role("button", name="Clock in").click()
    notice(page, "Clocked in")
    page.get_by_role("button", name="Clock in").click()
    expect(page.get_by_role("alert")).to_contain_text("Already clocked in today")
    page.get_by_label("Employee").nth(1).select_option(label="E101 – Alan Test")
    page.get_by_label("Date").fill("2026-11-16")
    page.get_by_label("In", exact=True).fill("09:30")
    page.get_by_label("Out", exact=True).fill("19:00")
    page.get_by_role("button", name="Save entry").click()
    expect(page.get_by_role("alert")).to_contain_text("reason")
    page.get_by_label("Reason").fill("badge reader broken")
    page.get_by_role("button", name="Save entry").click()
    notice(page, "Attendance saved")
    row = page.get_by_role("row", name=re.compile("2026-11-16.*E101"))
    expect(row.get_by_role("cell", name="LATE")).to_be_visible()
    expect(row.get_by_role("cell", name="1.5", exact=True)).to_be_visible()  # 9.5 h worked - 8 h standard
    page.get_by_label("Mark absences for").fill("2026-11-16")
    page.get_by_role("button", name="Mark absences").click()
    expect(page.get_by_text(re.compile(r"\d+ marked absent"))).to_be_visible()
    page.get_by_label("Status").last.select_option("ABSENT")
    expect(page.get_by_role("cell", name="LATE")).to_have_count(0)
    page.screenshot(path=f"{SHOTS}/7_attendance.png", full_page=True)
    ok("hr: attendance clock-in (duplicate refused), manual entry with reason (late + overtime), absences, filters")

    tab(page, "Leave")
    page.get_by_label("Employee").first.select_option(label="E101 – Alan Test")
    expect(page.get_by_role("cell", name="Annual leave")).to_be_visible()
    page.get_by_label("Leave type").select_option(label="Annual leave")
    page.get_by_label("From *").fill("2026-12-14")
    page.get_by_label("To *").fill("2026-12-16")
    expect(page.get_by_text("3 working days · 20.0 available")).to_be_visible()
    page.get_by_role("button", name="Submit request").click()
    notice(page, "Leave request submitted (3 working days)")
    row = page.get_by_role("row", name=re.compile("E101 Alan Test.*2026-12-14"))
    expect(row.get_by_role("cell", name="PENDING")).to_be_visible()
    assert row.get_by_role("button", name="Approve").count() == 0  # own request
    ok("hr: leave request with live working-day count and balance; requester cannot approve it")
    logout(page)

    login(page, "hr2b", "Leave-Approver-2026")
    expect(page.get_by_role("cell", name="E101 Alan Test")).to_be_visible()  # Approvals is the first page
    page.get_by_role("row", name=re.compile("E101 Alan Test")).get_by_role("button", name="Approve").click()
    notice(page, "Leave for E101 Alan Test approved")
    tab(page, "Leave")
    page.get_by_role("tab", name="Balances").click()
    page.get_by_label("Employee").first.select_option(label="E101 – Alan Test")
    page.get_by_label("Year").fill("2026")
    expect(page.get_by_role("row", name=re.compile("Annual leave")).get_by_role("cell", name="17.0")).to_be_visible()
    page.screenshot(path=f"{SHOTS}/8_leave.png", full_page=True)
    ok("hr 2: approves the leave from the approvals inbox; balance drops to 17.0 days")
    logout(page)

    # ---------------- finance 1 ----------------
    login(page, "fin1")
    expect(page.locator(".brand small")).to_have_text("Finance")
    tab(page, "Salary rates")
    page.get_by_label("Employee").select_option(label="E100 – Ada Lovelace")
    page.get_by_label("Monthly amount").fill("abc")
    page.get_by_role("button", name="Add rate").click()
    expect(page.get_by_role("alert")).to_contain_text("positive number")
    page.get_by_label("Monthly amount").fill("5000.00")
    page.get_by_label("Effective from").fill("2026-01-01")
    page.get_by_role("button", name="Add rate").click()
    notice(page, "Salary change submitted")
    expect(page.get_by_role("cell", name="PENDING")).to_be_visible()
    page.get_by_label("Employee").select_option(label="E101 – Alan Test")
    page.get_by_label("Monthly amount").fill("3200")
    page.get_by_label("Effective from").fill("2026-01-01")
    page.get_by_role("button", name="Add rate").click()
    notice(page, "Salary change submitted")
    ok("finance: salary validation; salary changes are submitted as PENDING")

    tab(page, "Allowances, bonuses, overtime, deductions")
    page.get_by_label("Employee").select_option(label="E100 – Ada Lovelace")
    items = [("ALLOWANCE", "Housing", "300.50", ""), ("BONUS", "Exam bonus", "100", "2026-11"),
             ("DEDUCTION", "Loan", "250.25", ""), ("BONUS", "Wrong entry", "999", "2026-11")]
    for kind, name, amount, period in items:
        page.get_by_label("Kind").select_option(kind)
        page.get_by_label("Name").fill(name)
        page.get_by_label("Amount").fill(amount)
        page.get_by_label("Period").fill(period)
        page.get_by_role("button", name="Add", exact=True).click()
        notice(page, f"{kind.lower()} added")
    page.get_by_label("Kind").select_option("OVERTIME")
    page.get_by_label("Name").fill("Weekend lab")
    page.get_by_label("Hours").fill("8")
    page.get_by_label("Hourly rate").fill("31.25")
    expect(page.get_by_label("= Amount")).to_have_value("250.00")
    page.get_by_label("Period").fill("2026-11")
    page.get_by_role("button", name="Add", exact=True).click()
    notice(page, "overtime added")
    expect(page.get_by_role("cell", name="8 × 31.25")).to_be_visible()
    row = page.get_by_role("row", name=re.compile("Wrong entry"))
    row.get_by_role("button", name="Delete").click()
    row.get_by_role("button", name=re.compile("Click again")).click()
    notice(page, "deleted")
    expect(page.get_by_role("cell", name="Wrong entry")).to_have_count(0)
    ok("finance: adds allowance, bonus, deduction and overtime (8 h x 31.25 = 250.00); deletes a wrong item")

    tab(page, "Employees")
    expect(page.get_by_role("cell", name="ACC-555")).to_be_visible()
    assert "NID-777" not in page.content()
    ok("finance: sees bank account but not national ID")

    tab(page, "Approvals")
    expect(page.get_by_text("Nothing to approve.").first).to_be_visible()  # own requests are not shown
    logout(page)

    login(page, "fin2")
    tab(page, "Approvals")
    expect(page.get_by_role("cell", name="E100 Ada Lovelace")).to_be_visible()
    for who in ["E100 Ada Lovelace", "E101 Alan Test"]:
        page.get_by_role("row", name=re.compile(who)).get_by_role("button", name="Approve").click()
        notice(page, f"Salary change for {who} approved")
    expect(page.get_by_text("Nothing to approve.").first).to_be_visible()
    ok("finance 2: approvals inbox shows fin1's salary changes; approves both")
    tab(page, "Budgets")
    page.get_by_label("Department *").select_option(label="CS – Computer Science")
    page.get_by_label("Yearly payroll budget").fill("9000")
    page.get_by_role("button", name="Save budget").click()
    notice(page, "Budget saved")
    expect(page.get_by_role("row", name=re.compile("CS – Computer Science")).get_by_text("0.0% used")).to_be_visible()
    tab(page, "Payroll runs")
    page.get_by_label("Period").fill("2026-11")
    expect(page.get_by_label("End")).to_have_value("2026-11-30")
    page.get_by_role("button", name="Calculate").click()
    notice(page, "Run calculated")
    expect(page.get_by_text("awaiting a second approver")).to_be_visible()
    assert page.get_by_role("button", name="Approve").count() == 0
    # ada: 5000 + 300.50 + 100 + 250 = 5650.50 gross, - 250.25 = 5400.25 net; alan: 3200; total 8600.25
    expect(page.get_by_role("cell", name="5,650.50").first).to_be_visible()
    expect(page.get_by_role("cell", name="5,400.25").first).to_be_visible()
    expect(page.get_by_role("cell", name="8,600.25").first).to_be_visible()
    page.screenshot(path=f"{SHOTS}/4_finance_run.png", full_page=True)
    page.get_by_label("Period").fill("2026-11")
    page.get_by_role("button", name="Calculate").click()
    expect(page.get_by_role("alert")).to_contain_text("already has a run")
    ok("finance 2: run calculated with correct gross/net; own run cannot be approved; duplicate period refused")
    logout(page)

    # ---------------- finance 1 again ----------------
    login(page, "fin1")
    tab(page, "Payroll runs")
    page.get_by_role("button", name="Approve").click()
    notice(page, "Run approved")
    expect(page.get_by_role("alert")).to_contain_text("CS – Computer Science is past its alert threshold (98.3% used)")
    confirm(page, "Process")
    notice(page, "Run processed")
    tab(page, "Payment history")
    page.get_by_role("button", name="Records").click()
    expect(page.get_by_role("cell", name="8,600.25").first).to_be_visible()
    page.get_by_label("Employee").select_option(label="E100 – Ada Lovelace")
    expect(page.get_by_role("cell", name="5,400.25").last).to_be_visible()
    page.screenshot(path=f"{SHOTS}/5_finance_history.png", full_page=True)
    ok("finance 1: approves fin2's run (budget warning shown), processes it; payment and per-employee history correct")
    page.get_by_role("row", name=re.compile("E100 Ada Lovelace")).get_by_role("button", name="Payslip").click()
    expect(page.get_by_text(re.compile(r"PS-2026-11-"))).to_be_visible()
    expect(page.get_by_role("cell", name="Weekend lab")).to_be_visible()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download PDF").click()
    path = dl.value.path()
    assert dl.value.suggested_filename == "payslip_2026-11_E100.pdf", dl.value.suggested_filename
    assert open(path, "rb").read(5) == b"%PDF-"
    page.screenshot(path=f"{SHOTS}/6_payslip.png", full_page=True)
    tab(page, "Salary rates")
    page.get_by_label("Employee").select_option(label="E100 – Ada Lovelace")
    expect(page.get_by_role("cell", name="fin1")).to_be_visible()
    page.get_by_role("row", name=re.compile("5,000.00")).get_by_role("button", name="History").click()
    expect(page.get_by_role("cell", name="APPROVED")).to_be_visible()
    ok("finance 1: payslip shows snapshot lines; signed PDF download works; salary history and approval trail")

    tab(page, "Dashboard")
    expect(page.get_by_role("img", name=re.compile("Gross payroll by month"))).to_be_visible()
    expect(page.locator(".stat").filter(has_text="Net paid").locator(".value")).to_have_text("8,600.25")
    expect(page.get_by_text(re.compile("Budget alerts:.*98.3% spent"))).to_be_visible()
    page.get_by_role("img", name=re.compile("Gross expenditure by department")).hover()
    page.screenshot(path=f"{SHOTS}/9_dashboard.png", full_page=True)
    page.get_by_role("button", name="Show table").first.click()
    expect(page.get_by_role("cell", name="Nov")).to_be_visible()
    tab(page, "Reports")
    expect(page.get_by_role("row", name=re.compile("^2026-11")).get_by_role("cell", name="8,600.25")).to_be_visible()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Export Excel").first.click()
    assert dl.value.suggested_filename == "payroll_monthly_2026.xlsx", dl.value.suggested_filename
    import openpyxl
    xlsx_path = os.path.join(SHOTS, dl.value.suggested_filename)
    dl.value.save_as(xlsx_path)
    ws = openpyxl.load_workbook(xlsx_path).active
    vals = {r[0]: r for r in ws.iter_rows(min_row=4, values_only=True)}
    assert abs(vals["2026-11"][8] - 8600.25) < 0.001, vals["2026-11"]
    ok("finance 1: dashboard tiles + charts with table view; reports table; Excel export contains the right numbers")

    tab(page, "Payments")
    page.get_by_label("Payroll run").select_option(label="2026-11 (#1)")
    expect(page.locator(".stat").filter(has_text="Outstanding").locator(".value")).to_have_text("8,600.25")
    page.get_by_role("row", name=re.compile("PAY-2026-11-R0001-E00002")).get_by_role("button", name="Mark paid").click()
    page.get_by_label("Bank transaction reference").fill("TRX-555001")
    page.get_by_role("button", name="Save", exact=True).click()
    notice(page, "marked paid")
    page.get_by_label("Statement lines").fill("PAY-2026-11-R0001-E00001, 5400.25, TRX-555002\nPAY-2026-11-R0001-E00002, 3000.00")
    page.get_by_role("button", name="Reconcile").click()
    expect(page.get_by_text("1 matched · 0 already reconciled · 1 amount mismatch")).to_be_visible()
    expect(page.locator(".stat").filter(has_text="Outstanding").locator(".value")).to_have_text("0.00")
    page.screenshot(path=f"{SHOTS}/10_payments.png", full_page=True)
    ok("finance 1: payments marked paid and reconciled; wrong statement amount is reported, not accepted")
    logout(page)

    # ---------------- employee portal ----------------
    login(page, "admin1")
    tab(page, "Users")
    page.get_by_label("Username").fill("ada")
    page.get_by_label("Initial password").fill("Ada-Portal-Pass-2026")
    page.get_by_label("Role", exact=True).select_option("EMPLOYEE")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("alert")).to_contain_text("employee number")
    page.get_by_label("Employee number").fill("E100")
    page.get_by_role("button", name="Create").click()
    notice(page, "User ada created")
    logout(page)
    login(page, "ada", "Ada-Portal-Pass-2026")
    expect(page.locator(".brand small")).to_have_text("Employee portal")
    nav = page.locator("nav.tabs").inner_text()
    assert "Payroll" not in nav and "Employees" not in nav and "Audit" not in nav
    expect(page.locator(".stat").filter(has_text="Current monthly salary").locator(".value")).to_have_text("5,000.00")
    expect(page.get_by_text("NID-777")).to_be_visible()  # own data only
    tab(page, "My payslips")
    page.get_by_role("row", name=re.compile("2026-11")).get_by_role("button", name="Open").click()
    expect(page.get_by_text(re.compile(r"PS-2026-11-0001-00001"))).to_be_visible()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download PDF").click()
    assert dl.value.suggested_filename == "payslip_2026-11_E100.pdf"
    tab(page, "My attendance")
    expect(page.get_by_role("button", name="Clock in")).to_be_disabled()  # HR clocked Ada in today
    tab(page, "My leave")
    page.get_by_label("Leave type").select_option(label="Sick leave")
    page.get_by_label("From *").fill("2026-12-21")
    page.get_by_label("To *").fill("2026-12-22")
    page.get_by_role("button", name="Submit request").click()
    notice(page, "Leave request submitted (2 working days)")
    expect(page.get_by_role("row", name=re.compile("Sick leave.*2026-12-21")).get_by_role("cell", name="PENDING")).to_be_visible()
    page.screenshot(path=f"{SHOTS}/11_portal.png", full_page=True)
    ok("employee portal: admin links account to E100; Ada sees own profile, salary, payslip PDF, attendance; requests leave")
    logout(page)

    assert not errors, errors
    ok("no unexpected browser console or page errors")
    b.close()
print(f"\nAll {passed} UI checks passed against {BASE}")
