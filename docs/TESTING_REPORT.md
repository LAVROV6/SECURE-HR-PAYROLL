# Testing report

**Latest run: 8 Dec 2026.** Environment: Ubuntu 24.04, Python 3.13, Node 22, FastAPI, SQLAlchemy 2, Alembic,
**MySQL Server 8.0.46**, Chrome 158 (headless, via Playwright). Raw outputs: [test-results/](test-results/).
Earlier run (27 Nov 2026, Python 3.14, MySQL 8.4) is kept below where still relevant.

**Change on 8 Dec 2026:** two-factor authentication (TOTP, RFC 6238) was **restored** because the course
specification requires it (it had been removed on 27 Nov). Every suite below signs in with password + code.

**Rule used for this report: a result is listed as PASSED only if the test was actually executed.**
Items that could not be executed are listed as NOT RUN, with the reason.

## Summary

| Suite | How to run | Result |
|---|---|---|
| Backend unit/integration tests (SQLite) | `cd backend && venv/bin/pytest -q` | **PASSED, 176/176**, no warnings (run with `-W error::DeprecationWarning`) ([output](test-results/pytest_sqlite.txt)) |
| Backend tests against MySQL 8 (`hrdb_test`) | `set -a; . ./.env.mysql-test; set +a; venv/bin/pytest -q` | **PASSED, 176/176**, no warnings ([output](test-results/pytest_mysql.txt)) |
| Migration ↔ model consistency | `bash backend/tools/check_migrations.sh` | **PASSED**: "No new upgrade operations detected"; upgrade 0001 → 0013 with data keeps rows ([output](test-results/check_migrations.txt)) |
| Fresh MySQL setup + migrations 0001 → 0013 | `bash deploy/setup_mysql.sh` on a new MySQL 8.0.46 | **PASSED**: 29 tables, `hr_app` cannot create tables |
| Browser signing code + UI, **on MySQL as `hr_app`** (least privilege) | backend on `hrdb` with the real grants, Vite proxy, `e2e.mjs` + `ui_test.py` | **PASSED, 12/12 and 26/26** ([output](test-results/e2e_ui_mysql.txt)). Proves every table the UI touches has the grants it needs |
| Browser signing code + UI (SQLite throwaway stack) | `npm run test:e2e` | **PASSED, 12/12 and 26/26 in 4 of 4 consecutive runs** after the fix below ([output](test-results/e2e_ui_sqlite.txt)). Before it, check 25 failed intermittently (2 of 3 runs at worst): the *Role* field's accessible name included every option once the roles had loaded, so the exact label match only worked if the test was faster than the page. Fixed in `Field` (AUDIT_REPORT #28) |
| MySQL security checks (grants, triggers, ciphertext) | `docs/MYSQL_SETUP.md` §4 | **PASSED** ([output](test-results/mysql_checks.txt)): `hr_app` has table-level grants only; DROP/UPDATE/DELETE on `audit_log` denied to `hr_app`; even the MySQL administrator gets `ERROR 1644 audit_log is append-only`; national ID, bank account, phone, salary amounts and 2FA secrets are AES-GCM ciphertext; passwords Argon2id; recovery codes HMAC-SHA256 |
| Same UI test over HTTPS on the LAN interface | backend on `https://192.168.0.51:8443` (TLS), Vite proxy with CA verification | **PASSED, 15/15** on 27 Nov with the earlier UI test; **not re-run** with the current 26-check version (needs the owner's laptop) |
| TLS checks | curl/openssl against the HTTPS backend | **PASSED** on 27 Nov (details below) |
| Wrong encryption key detection | start-up with a different `FIELD_MASTER_KEY` | **PASSED** on 27 Nov: refused to start with a clear message |
| Production build | `npx vite build` | **PASSED** |
| Two separate computers | `docs/DEPLOYMENT_TWO_COMPUTERS.md`, `scripts/check_server.sh` | **NOT RUN**: needs two physical computers (owner) |

## Two-factor authentication tests (`test_mfa.py`, 14, plus 7 in `test_auth.py`)

RFC 6238 reference vectors (SHA-1) · enrolment: QR/otpauth URI, secret stored as AES-GCM ciphertext,
8 recovery codes stored only as hashes · password alone issues no session (the factor-1 token is refused by
`/auth/keys`) · access token refused as factor-1 token · wrong code refused and audited · **same code cannot be
used twice** (replay) · code from 5 minutes ago refused · wrong codes lock the account like wrong passwords ·
recovery code works once · recovery codes not accepted before enrolment · invalid / malformed tokens ·
admin *Reset 2FA* ends sessions and forces re-enrolment (signed, audited) · RBAC + no self-reset ·
setup idempotent until enrolment completes. UI checks 2–3 cover the same in the browser (enrolment screen,
wrong code, recovery codes shown once, recovery code single use).

## Backend tests (176)

| File | Tests | Covers |
|---|---|---|
| `test_auth.py` | 7 | wrong password audited, unknown user same error, password alone issues no session, password + code issues tokens + audited, success resets failed count, lock-out, refresh rotation + reuse detection |
| `test_mfa.py` | 14 | two-factor authentication (see the section above) |
| `test_password_reset.py` | 15 | forgot-password flow with RSA-OAEP delivery, admin resets, temporary password must be changed |
| `test_signatures.py` | 11 | signed accepted; unsigned, tampered body/path/method, replayed, stale, other user's key, revoked key rejected; response signature verified + tamper detected; signature stored in audit |
| `test_rbac.py` | 21 | every route declares a permission; **every protected endpoint (31) × {no token, unsigned, each unauthorized role}**; 14 forbidden role/endpoint cells; denials audited; 401 unauthenticated; no escalation via body; deactivated user loses access; SQL-injection strings inert |
| `test_encryption_payroll.py` | 13 | PII and salary ciphertext in DB; field visibility per role; blind index duplicate detection; GCM tamper; no cross-column ciphertext; payroll calculation; idempotent run; separation of duties; process only after approval; **rollback on mid-run failure**; audit has no amounts; audit append-only; admin sees no salaries |
| `test_features.py` | 29 | overtime = hours × rate; overtime validation; **full formula** (gross 5650.50 / net 5400.25); payroll record ciphertext; no-rate employee skipped; rate history closes previous rate; duplicate period 409 / cancel / recalc; cancel only CALCULATED; employee payroll history; period format; pay-item delete + RBAC; deleting items leaves past runs unchanged; contract update + RBAC + date check; contract type validation; employee validation (email, date, blank name, category, department, duplicate); update audited and signed; PII view audited; department update/inactive; admin self-role guards; permission change immediate; user password policy + Argon2id hash; password reset ends sessions; audit filter; expired / forged / `alg=none` JWT rejected; login rate limit (429); health; second rollback variant |

| `test_m1_payslips.py` … `test_m8_selfservice.py` | 62 | modules 1–8: payslips (6), approvals (11), attendance (8), leave (9), lifecycle (4), reports (6), payments (6), budgets (4), employee self-service (8) |
| `test_csv_import.py` | 4 | CSV import: column mapping, category/contract mapping, payroll gross/net equal the CSV, re-run creates no duplicates, bad rows reported while good rows import, dry run writes nothing |

Last run: `176 passed, 1 warning` on SQLite and on MySQL (the warning is a Starlette deprecation notice in the test client).

Note on an earlier result: before the fixes, the same suite gave **32 failed / 21 passed**, not the
"53 passed" stated in the original README (see `AUDIT_REPORT.md` #1).

## Frontend tests

`npm run test:e2e` builds a throwaway stack (temporary SQLite database, random keys, backend on 8100,
Vite on 5180), runs both suites, then deletes everything.

`e2e.mjs` (browser code in Node), 12/12:
password + TOTP login (wrong code refused) + key registration; signed GET with response verification; HR/Finance field visibility;
403s through the signed client; payroll separation of duties; body altered after signing → 401;
replayed request → 401; altered / wrong-nonce response rejected; audit shows signature.invalid /
signature.replay / signed approvals without amounts; logout invalidates the signed session;
**11** two refreshes started at the same moment share one call, and 4 parallel requests with an expired access
token survive (fails on the previous client: the second refresh reused the token and the server ended the session);
**12** signing out waits for requests already running, so they complete and no `signature.invalid` is logged.

`ui_test.py` (headless Chromium/Chrome), 26/26:
1 login errors (empty, wrong password) · 2 2FA enrolment (QR + key), wrong code refused, recovery codes shown once ·
3 recovery code works once · 4 admin password + code opens the dashboard ·
5 departments create/rename/duplicate error · 6 user creation with password policy, role change, deactivation ·
7 permission matrix, own role locked · 8 settings validated on the server · 9 audit log + result filter, overview ·
10 HR form validation, registration, PII visible / bank hidden · 11 HR edit, view record, search · 12 contracts add + end ·
13 attendance clock-in, manual entry, absences, filters · 14 leave request with working-day count; requester cannot approve ·
15 second HR officer approves leave, balance drops · 16 salary validation, changes PENDING ·
17 allowance / bonus / deduction / overtime (8 h × 31.25 = 250.00) + delete · 18 Finance sees bank, not national ID ·
19 second officer approves salary changes · 20 run calculated with correct gross/net, no self-approval, duplicate refused ·
21 approve (budget warning) + process; payment and history · 22 payslip lines, signed PDF, approval trail ·
23 dashboard, reports, Excel export · 24 payments paid + reconciled, wrong amount reported ·
25 employee self-service portal · 26 no browser console/page errors.

Screenshots from the run: `docs/screenshots/`.

## CSV import into the real MySQL database (27 Nov 2026)

`venv/bin/python -m tools.import_employees_csv university_engineering_employees_40.csv` (dry run first):

| Check | Result |
|---|---|
| Rows imported | **40 of 40**, 0 skipped, 0 errors |
| Departments | 4 created (CMPE, CIVE, EEE, BME), 10 employees each |
| Stored | 40 employees, 40 contracts, 40 ACTIVE salary rates, 116 recurring pay items (36 bonuses: 4 part-time rows have bonus 0), 80 lifecycle events |
| Payroll engine vs CSV | basic, allowances, bonus, deductions, gross and net equal the CSV for all 40 |
| Through the running frontend proxy (hr1, finance1) | HR list 40 (department, email, phone match); Finance list 40, salary + pay items match; phone stored as ciphertext in MySQL |
| Full payroll run on a throwaway copy | 40 records, 0 mismatches, total net 108,223.00 = CSV; approved by 2nd officer and processed |
| Not imported | `gender` (no column in `employees`) |

## Integration / deployment tests executed on one computer

The backend was started with TLS on the laptop's LAN address `192.168.0.51:8443` and certificates from
`deploy/make_certs.sh`:

| Check | Result |
|---|---|
| `curl --cacert ca.pem https://192.168.0.51:8443/api/v1/health` | `{"status":"ok","database":"ok"}` |
| same without the CA | refused, curl exit 60 (certificate not trusted) |
| plain `http://` on the TLS port | refused (exit 52) |
| negotiated protocol | TLSv1.3, TLS_AES_256_GCM_SHA384, verify return code 0 |
| HSTS and `X-Server-Signature` headers | present |
| backend bound to LAN IP only | `https://127.0.0.1:8443` not reachable |
| Vite proxy **without** `NODE_EXTRA_CA_CERTS` | every API call fails ("unable to verify the first certificate"): fails closed |
| Vite proxy with CA → full UI test | 15/15 passed; backend log shows client address 192.168.0.51 |

This exercises real TLS over the network interface, certificate verification and the proxy path. It does
**not** replace a test with two physical computers (firewall rule between hosts, different IPs in the audit log).

## Still to execute (needs the owner)

1. **Two computers**: `docs/DEPLOYMENT_TWO_COMPUTERS.md`, including `scripts/check_server.sh` from
   Computer 2, the audit-log IP check, and one sign-in with 2FA from Computer 2.
2. **UI test over HTTPS on the LAN** with the current 26-check `ui_test.py`.
3. **On the laptop's own MySQL** (8.4): apply the upgrade (`README.md` → *Upgrading an existing installation*), then
   re-run `pytest` against `hrdb_test` there.

The MySQL test suite and the MySQL checks, open on 27 Nov, were executed on 8 Dec (see the summary).
Record the remaining results here when done.
