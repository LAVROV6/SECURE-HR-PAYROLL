# Testing report

Environment: Ubuntu (Linux 7.0), Python 3.14.4, Node 22.17, FastAPI 0.162, SQLAlchemy 2.1, Alembic 1.20,
MySQL Server 8.4.13 (installed), Chromium via Playwright 1.65. Date: 27 Nov 2026.

**Change on 27 Nov 2026:** two-factor authentication (TOTP) was removed at the owner's request; login is username + password. The 2FA tests were removed with it.

**Rule used for this report: a result is listed as PASSED only if the test was actually executed.**
Items that could not be executed are listed as NOT RUN, with the reason.

## Summary

| Suite | How to run | Result |
|---|---|---|
| Backend unit/integration tests (SQLite) | `cd backend && venv/bin/pytest -q` | **PASSED, 147/147** |
| Backend tests against MySQL 8 (`hrdb_test`) | `set -a; . ./.env.mysql-test; set +a; venv/bin/pytest -q` | **NOT RUN**: MySQL is now set up (`setup_mysql.sh` done, app runs on `hrdb`), but the test suite has not yet been run against `hrdb_test` |
| Migration ↔ model consistency | `alembic upgrade head && alembic check` on an empty database | **PASSED**: "No new upgrade operations detected"; upgrade 0001 → 0011 with data keeps rows (`tools/check_migrations.sh`, SQLite) |
| Migration 0011 (remove 2FA) on the real MySQL `hrdb` | `alembic upgrade head` | **PASSED**: totp_* columns and `mfa_recovery_codes` dropped, 4 users kept |
| Browser signing code vs live backend | `frontend/scripts/e2e.mjs` (via `npm run test:e2e`) | **PASSED, 10/10** |
| Real UI in Chromium, all roles | `frontend/scripts/ui_test.py` (via `npm run test:e2e`) | **PASSED, 24/24**, no console errors |
| Same UI test over HTTPS on the LAN interface | backend on `https://192.168.0.51:8443` (TLS), Vite proxy with CA verification | **PASSED, 15/15** with the earlier UI test (which still included 2FA); **not re-run** with the current 24-check version |
| TLS checks | curl/openssl against the HTTPS backend | **PASSED** (details below) |
| Wrong encryption key detection | start-up with a different `FIELD_MASTER_KEY` | **PASSED**: refused to start with a clear message |
| Production build | `npx vite build` | **PASSED** |
| Two separate computers | `docs/DEPLOYMENT_TWO_COMPUTERS.md`, `scripts/check_server.sh` | **NOT RUN**: only one computer was available |

## Backend tests (147)

| File | Tests | Covers |
|---|---|---|
| `test_auth.py` | 7 | wrong password audited, unknown user same error, password login issues tokens + audited, success resets failed count, removed 2FA endpoints return 404, lock-out, refresh rotation + reuse detection |
| `test_signatures.py` | 11 | signed accepted; unsigned, tampered body/path/method, replayed, stale, other user's key, revoked key rejected; response signature verified + tamper detected; signature stored in audit |
| `test_rbac.py` | 21 | every route declares a permission; **every protected endpoint (31) × {no token, unsigned, each unauthorized role}**; 14 forbidden role/endpoint cells; denials audited; 401 unauthenticated; no escalation via body; deactivated user loses access; SQL-injection strings inert |
| `test_encryption_payroll.py` | 13 | PII and salary ciphertext in DB; field visibility per role; blind index duplicate detection; GCM tamper; no cross-column ciphertext; payroll calculation; idempotent run; separation of duties; process only after approval; **rollback on mid-run failure**; audit has no amounts; audit append-only; admin sees no salaries |
| `test_features.py` | 29 | overtime = hours × rate; overtime validation; **full formula** (gross 5650.50 / net 5400.25); payroll record ciphertext; no-rate employee skipped; rate history closes previous rate; duplicate period 409 / cancel / recalc; cancel only CALCULATED; employee payroll history; period format; pay-item delete + RBAC; deleting items leaves past runs unchanged; contract update + RBAC + date check; contract type validation; employee validation (email, date, blank name, category, department, duplicate); update audited and signed; PII view audited; department update/inactive; admin self-role guards; permission change immediate; user password policy + Argon2id hash; password reset ends sessions; audit filter; expired / forged / `alg=none` JWT rejected; login rate limit (429); health; second rollback variant |

| `test_m1_payslips.py` … `test_m8_selfservice.py` | 62 | modules 1–8: payslips (6), approvals (11), attendance (8), leave (9), lifecycle (4), reports (6), payments (6), budgets (4), employee self-service (8) |
| `test_csv_import.py` | 4 | CSV import: column mapping, category/contract mapping, payroll gross/net equal the CSV, re-run creates no duplicates, bad rows reported while good rows import, dry run writes nothing |

Last run: `147 passed, 1 warning in 133.66s` (the warning is a Starlette deprecation notice in the test client).

Note on an earlier result: before the fixes, the same suite gave **32 failed / 21 passed**, not the
"53 passed" stated in the original README (see `AUDIT_REPORT.md` #1).

## Frontend tests

`npm run test:e2e` builds a throwaway stack (temporary SQLite database, random keys, backend on 8100,
Vite on 5180), runs both suites, then deletes everything.

`e2e.mjs` (browser code in Node), 10/10:
password login + key registration; signed GET with response verification; HR/Finance field visibility;
403s through the signed client; payroll separation of duties; body altered after signing → 401;
replayed request → 401; altered / wrong-nonce response rejected; audit shows signature.invalid /
signature.replay / signed approvals without amounts; logout invalidates the signed session.

`ui_test.py` (headless Chromium), 24/24:
1 login errors (empty, wrong password) · 2 admin password login opens the dashboard ·
3 departments create/rename/duplicate error · 4 user creation with password policy, role change, deactivation ·
5 permission matrix, own role locked · 6 settings validated on the server · 7 audit log + result filter, overview ·
8 HR form validation, registration, PII visible / bank hidden · 9 HR edit, view record, search · 10 contracts add + end ·
11 attendance clock-in, manual entry, absences, filters · 12 leave request with working-day count; requester cannot approve ·
13 second HR officer approves leave, balance drops · 14 salary validation, changes PENDING ·
15 allowance / bonus / deduction / overtime (8 h × 31.25 = 250.00) + delete · 16 Finance sees bank, not national ID ·
17 second officer approves salary changes · 18 run calculated with correct gross/net, no self-approval, duplicate refused ·
19 approve (budget warning) + process; payment and history · 20 payslip lines, signed PDF, approval trail ·
21 dashboard, reports, Excel export · 22 payments paid + reconciled, wrong amount reported ·
23 employee self-service portal · 24 no browser console/page errors.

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

1. **MySQL 8**: setup is done and the app runs on MySQL. Still to run:
   `set -a; . ./.env.mysql-test; set +a; venv/bin/pytest -q`, and the checks in
   `docs/MYSQL_SETUP.md` §4 (grants, ciphertext, append-only trigger; `SHOW TRIGGERS` needs `sudo mysql`).
2. **Two computers**: `docs/DEPLOYMENT_TWO_COMPUTERS.md`, including `scripts/check_server.sh` from
   Computer 2 and the audit-log IP check.

Record those results here when done.
