# Feature modules (expansion, Nov 2026)

Each module lists: database changes (migration), API, screens, rules, and the automated tests that cover it.
Endpoint permissions are enforced on the server. `tests/test_rbac.py` checks **every** endpoint
automatically (no token → 401, unsigned → 401, every role without the permission → 403).

Migrations are additive and keep existing data. `backend/tools/check_migrations.sh` applies them to an
empty database, compares with the models, and upgrades a populated revision-0001 database to make sure
nothing is lost and new permissions are granted to the default roles.

---

## 1. Payslips and salary history

**Database (migration 0002):** `payroll_record_items` is a snapshot of each allowance / bonus / overtime /
deduction line used in a payroll record (amounts AES-256-GCM encrypted). A later change or deletion of
a pay item never changes an issued payslip.

**API**

| Endpoint | Permission | Notes |
|---|---|---|
| `GET /payroll/runs/{run}/payslips/{employee}` | `payslip:read` | JSON payslip: header, lines, gross, deductions, net, payment status |
| `GET /payroll/runs/{run}/payslips/{employee}/pdf` | `payslip:read` | PDF (Unicode font, so Turkish names work); every download is audited (`payslip.download`) |
| `GET /employees/{id}/salary-history` | `salary_rate:read` | rate timeline with change amount and % against the previous active rate, and who requested it |

**Rules:** the position printed is the contract *in force during the pay period*. The bank account is
masked (`•••• 7766`). A payslip of a run that is not yet APPROVED/PROCESSED is marked **DRAFT**.

**Screens:** Finance → Payroll runs / Payment history → *Records* → *Payslip* → *Download PDF*.
Finance → Salary rates shows the history with changes.

**Tests:** `tests/test_m1_payslips.py` (6): snapshot lines, survival after item deletion, PDF + Unicode +
audit, permissions and 404s, salary history changes, position from contract in force.
UI test step 18 downloads the PDF through the signed channel and checks it starts with `%PDF-`.

## 2. Multi-level approvals

**Database (migration 0003):** `approval_events` holds the complete history: who CREATED, APPROVED
(with level), REJECTED, CANCELLED, MODIFIED or PROCESSED what, when, and their comment.
`system_settings` holds the policy. New columns: `employee_salary_rates.status / approved_by / approved_at`
(existing rates were set to ACTIVE); `payment_runs.approvals_done / approvals_required`.

**Workflows**

* **Salary adjustments:** Finance officer A requests (PENDING). Officer B approves (ACTIVE; the
  previous rate is closed the day before, and back-dated changes are fitted between existing rates) or
  rejects with a reason. A cannot approve their own request. Only ACTIVE rates are paid.
* **Payroll runs:** officer A calculates. `payroll.approval_levels` (1–3, set by the administrator) is
  copied into the run at creation. Each level must be approved by a **different** officer who is not
  the creator. Any eligible officer can reject with a reason (the period can then be recalculated).
  Only fully APPROVED runs can be processed, by a user with `payroll_run:process`.
* HR creates employee records (`employee:create`); Finance never can, and vice versa for payroll.

| Endpoint | Permission |
|---|---|
| `POST /salary-rates/{id}/approve`, `/reject` | `salary_rate:approve` |
| `GET /salary-rates/{id}/history` | `salary_rate:read` |
| `POST /payroll/runs/{id}/approve` (optional comment), `/reject` (reason required) | `payroll_run:approve` |
| `GET /payroll/runs/{id}/history` | `payroll_run:read` |
| `GET /approvals/pending`: only items the caller may decide | `approval:read` |
| `GET /settings`, `PUT /settings/{key}` | `settings:read`, `settings:update` (Admin) |

**Settings:** `payroll.approval_levels` (default 1), `salary.approval_required` (default true).
With two levels you need three Finance officers: creator + two approvers.

**Screens:** Finance → *Approvals* (inbox with approve / reject-with-reason), *Payroll runs*
(approval progress "approvals 1/2", History), *Salary rates* (status, History). Admin → *Settings*.

**Tests:** `tests/test_m2_approvals.py` (11): pending until approved, no self-approval, rejection needs a
reason, timeline fitting, switch-off setting, HR/Admin cannot approve, two distinct approvers for two
levels, same officer twice refused, creator refused, rejection frees the period, level captured at
creation, inbox contents, settings validation/RBAC/audit.

## 3. Attendance

**Database (migration 0004):** `attendance_records`: one row per employee per day
(`UNIQUE(employee_id, work_date)`, index on `work_date`). It stores clock-in/out (local time),
status PRESENT / LATE / ABSENT / ON_LEAVE, minutes late, worked and overtime minutes, source
CLOCK / MANUAL / SYSTEM, and a note.

**Rules (Admin → Settings):** `attendance.work_start` (09:00), `attendance.late_grace_minutes` (10),
`attendance.standard_hours` (8), `attendance.timezone` (Europe/Istanbul).
* late if arrival > start + grace (minutes late counted from the start time)
* worked = out − in; overtime = worked − standard hours (if positive)
* manual entries and corrections **require a reason**; each change is stored in the record's history and audited
* absences are marked per weekday for ACTIVE employees without a record (employees on approved leave
  are marked ON_LEAVE once module 4 is active); weekends and future dates are refused

| Endpoint | Permission |
|---|---|
| `POST /attendance/clock-in`, `/clock-out` `{employee_id}` | `attendance:manage` (HR) |
| `PUT /attendance` (create/correct a day) | `attendance:manage` |
| `POST /attendance/mark-absences {work_date}` | `attendance:manage` |
| `GET /attendance?employee_id&date_from&date_to&status&limit&offset` → `{total, items}` | `attendance:read` (HR, Finance) |
| `GET /attendance/summary?period=YYYY-MM` | `attendance:read` |
| `GET /attendance/{id}/history` | `attendance:read` |

**Overtime link:** Finance → Allowances… → kind OVERTIME → *Use attendance hours* fills in the hours
from the monthly summary. The hourly rate is entered by Finance; no rate is invented.

**Screens:** HR → *Attendance*: clock-in desk, mark absences, manual entry, filterable paginated
history, monthly summary.

**Tests:** `tests/test_m3_attendance.py` (8): on-time + overtime, late after grace, rules follow settings
(+ invalid time/zone), clock-out without clock-in, inactive employee, manual correction validation +
history + audit, absences (existing/weekend/future), filters + pagination + summary, RBAC.
UI test step 11.

## 4. Leave management

**Database (migration 0005):** `leave_types` (code UNIQUE, days per year, limited-by-balance, paid, active),
`leave_allocations` (per employee/type/year override, `UNIQUE(employee_id, leave_type_id, year)`),
`leave_requests` (indexes on employee+start date and status). Defaults seeded: Annual 20, Sick 10, Unpaid (unlimited).

**Rules**
* days = weekdays (Mon–Fri) in the range; public holidays are not modelled
* a request cannot cross a calendar year, overlap a PENDING/APPROVED request, or exceed the balance
* balance: available = entitlement − approved − pending (entitlement = allocation, else the type default)
* the approver cannot be the requester or the employee concerned; approval **re-checks the balance in the
  same transaction** (employee row locked on MySQL) and marks attendance days ON_LEAVE (replacing system
  absences, never real clock-ins)
* cancel: pending requests, or approved leave that has not started (its ON_LEAVE rows are removed)

| Endpoint | Permission (HR) |
|---|---|
| `GET /leave/types` · `POST /leave/types` · `PATCH /leave/types/{id}` | `leave:read` · `leave_type:manage` |
| `PUT /leave/allocations` · `GET /leave/balances?employee_id&year` | `leave:manage` · `leave:read` |
| `POST /leave/requests` (on behalf) · `GET /leave/requests?status&employee_id&limit&offset` | `leave:manage` · `leave:read` |
| `POST /leave/requests/{id}/approve` · `/reject` (reason) · `/cancel` · `GET …/history` | `leave:approve` · `leave:manage` · `leave:read` |

**Screens:** HR → *Leave* (Requests / Balances / Leave types) and HR → *Approvals* (leave inbox).

**Tests:** `tests/test_m4_leave.py` (9): default types and balances, weekday counting, validation and
overlap, approval rules + attendance link + history, absences respect leave, reject/cancel (future vs
started), allocation override + re-check at approval, type management RBAC, inbox. UI steps 12–13.

## 4b. Onboarding, offboarding and employment history

**Database (migration 0006):** `employment_events` (history timeline, non-sensitive details only;
existing employees get a HIRED event), `lifecycle_tasks` (checklists), `users.employee_id` (UNIQUE link
from a login to an employee, used by offboarding and the self-service portal).

* History is recorded automatically: hired, department / status / category change, contract start / end,
  onboarding started/completed, offboarded. Personal data never enters it.
* Onboarding creates a 5-step checklist; HR can add tasks; completing all tasks records ONBOARDING_COMPLETED.
* **Offboarding is one transaction:** status TERMINATED, active contracts ended on the last working day,
  leave after that day cancelled, linked portal accounts deactivated (sessions and signing keys revoked),
  offboarding checklist created. Setting TERMINATED by a plain edit is refused.

| Endpoint | Permission |
|---|---|
| `GET /employees/{id}/history`, `GET /employees/{id}/lifecycle` | `employee:read` |
| `POST /employees/{id}/onboarding`, `POST /employees/{id}/lifecycle-tasks`, `POST /lifecycle-tasks/{id}`, `POST /employees/{id}/offboard` | `employee:update` |

**Screens:** HR → Employees → *View*: employment history, checklists, offboard form.
**Tests:** `tests/test_m4b_lifecycle.py` (4). UI step 9.

## 5. Payroll analytics and reports

**Database (migration 0007):** `payroll_records.department_id`, the department **snapshot at calculation
time** (existing records back-filled from the employee's current department), so transfers never
rewrite past expenditure.

Only **APPROVED and PROCESSED** runs are counted; drafts, rejected and cancelled runs never appear.

| Endpoint | Output |
|---|---|
| `GET /reports/payroll/monthly?year` | 12 months × basic/allowances/bonuses/overtime/gross/deductions/net + totals |
| `GET /reports/payroll/departments?year[&period]` | department expenditure (monthly or annual) |
| `GET /reports/payroll/annual?year` | per-employee annual totals |
| `GET /reports/payroll/{monthly,departments,annual}/{pdf,xlsx}` | the same as a PDF or Excel file (audited `report.export`) |
| `GET /reports/dashboard` | headline numbers |

All need `report:read` (Finance). **Screens:** Finance → *Dashboard* (tiles, 12-month stacked chart of gross
by component, department bar chart, each with a hover tooltip, legend and "Show table"; colours validated
for colour-blind separation in light and dark themes) and Finance → *Reports* (three tables with
PDF / Excel export).

**Tests:** `tests/test_m5_reports.py` (6): monthly figures and draft exclusion, department snapshot after a
transfer, annual by employee, Excel numbers read back with openpyxl, PDF exports + audit, dashboard + RBAC.
UI step 21 downloads the Excel file and checks the November net in the workbook.

## 6. Payment tracking and reconciliation

**Database (migration 0008):** `payments`, one row per payroll record of a PROCESSED run
(`UNIQUE(record_id)`, `UNIQUE(reference)`, index on run+status). The amount is **not copied**: it is the
record's encrypted net pay, so the payment and the payslip can never disagree. Runs that were already
processed before the upgrade get PENDING payments.

**Life cycle:** processing a run creates its payments **in the same transaction** (reference
`PAY-<period>-R<run>-E<employee>`) → Finance marks each PAID with the bank's transaction reference, or
FAILED with a reason (a failed payment can be paid again) → reconciliation.

**Reconciliation:** paste statement lines `reference, amount[, bank reference]`. A line is accepted only
when the reference exists and the amount equals the net pay **exactly**; accepted lines become PAID and
reconciled. Unknown references, amount mismatches, duplicates and already-reconciled lines are reported and
nothing is changed for them. A reconciled payment cannot be marked failed.

| Endpoint | Permission (Finance) |
|---|---|
| `GET /payments?run_id&status&q&limit&offset` · `GET /payroll/runs/{id}/payment-summary` | `payment:read` |
| `POST /payments/{id}/mark-paid` · `/mark-failed` · `POST /payments/reconcile` | `payment:manage` |
| `GET /payroll/runs/{id}/payments/xlsx` (bank transfer file, full accounts, audited) | `payment:manage` |

Payslips show the payment status and reference. **Screens:** Finance → *Payments*; the run list shows "x/y paid".
**Tests:** `tests/test_m6_payments.py` (6). UI step 22. `tools/check_migrations.sh` proves the backfill.

## 7. Department budgets

**Database (migration 0009):** `department_budgets` (`UNIQUE(department_id, year)`, amount, alert threshold %,
note). Budgets are organisational figures, not personal data, so they are stored unencrypted.

* spent = gross pay of APPROVED + PROCESSED runs of the year, by the department snapshot of each record
* projected = spent + gross of runs awaiting approval
* status: **OVER** (spent > budget), **WARNING** (spent ≥ threshold), OK, or NO_BUDGET
* when a payroll approval makes a run count as spent, the response lists departments that reached their
  threshold (`budget_warnings`), shown to the approver. It warns, never blocks: the decision stays with the officer.

| Endpoint | Permission (Finance) |
|---|---|
| `GET /budgets?year` (utilization per department) · `GET /budgets/alerts?year` | `budget:read` |
| `PUT /budgets {department_id, year, amount, alert_threshold_pct, note}` (create or update, audited) | `budget:manage` |

**Screens:** Finance → *Budgets* (utilization meter with the threshold marker, a status badge with icon and
text, never colour alone), alert banner on the Dashboard, warning after approving a run.
**Tests:** `tests/test_m7_budgets.py` (4). UI steps 17 and 19.
