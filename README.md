# Secure University HR & Payroll

Term project for the CMSE512 / CMPE552 *Database and File Security* course (M.S. Software Engineering,
Eastern Mediterranean University), Fall 2026. Problem from the course list: *2. University accounting salary
subsystem*. Author: **Nicolas Marvin Sawitko (26500189)**, built with AI-assisted development (Claude Code).

A distributed web application for university staff records and payroll with three roles
(Administrator, HR Officer, Finance Officer):

* **Backend** (`backend/`): Python FastAPI + SQLAlchemy + MySQL 8, Alembic migrations.
* **Frontend** (`frontend/`): React + Vite, WebCrypto request signing.
* **Security**: two-factor sign-in (password + TOTP code from an authenticator app, RFC 6238) for every account,
  Argon2id passwords with account lock-out, JWT, role-based
  access control enforced on every endpoint, AES-256-GCM encryption of sensitive columns, RSA signatures
  on every request and response with replay protection, TLS, least-privilege MySQL accounts, append-only audit log.

## Documentation

| Document | Contents |
|---|---|
| [docs/BACKEND_SETUP.md](docs/BACKEND_SETUP.md) | install, configure, start/stop the backend |
| [docs/FRONTEND_SETUP.md](docs/FRONTEND_SETUP.md) | install, start/stop the frontend |
| [docs/MYSQL_SETUP.md](docs/MYSQL_SETUP.md) | MySQL 8 install, accounts, grants, backup |
| [docs/DEPLOYMENT_TWO_COMPUTERS.md](docs/DEPLOYMENT_TWO_COMPUTERS.md) | server + client computers, TLS, firewall |
| [docs/SECURITY.md](docs/SECURITY.md) | security architecture and the test for each mechanism |
| [docs/PASSWORD_RESET.md](docs/PASSWORD_RESET.md) | forgot password: RSA-OAEP delivery, Argon2id storage, key lifecycle |
| [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) | tables, constraints, encrypted columns, payroll formula |
| [docs/API.md](docs/API.md) | every endpoint and its permission |
| [docs/TESTING_REPORT.md](docs/TESTING_REPORT.md) | what was tested, how, and the results |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | common problems and fixes |
| [docs/AUDIT_REPORT.md](docs/AUDIT_REPORT.md) | defects found in the original project and their status |

## Quick start: everything on one computer (Ubuntu)

Terminal 1, backend (from the project root):

```bash
sudo apt update && sudo apt install -y python3 python3-venv mysql-server nodejs npm openssl curl fonts-dejavu-core
cd backend
python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
bash deploy/setup_mysql.sh          # asks for your sudo password; creates DB, accounts, tables, grants
venv/bin/python -m app.seed         # prints admin1 / hr1 / finance1 / finance2 with initial passwords
venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2, frontend (from the project root):

```bash
cd frontend
npm ci
npm run dev                         # open http://localhost:5173
```

For the two-computer deployment follow [docs/DEPLOYMENT_TWO_COMPUTERS.md](docs/DEPLOYMENT_TWO_COMPUTERS.md).

**Shut down:** sign out in the browser, Ctrl+C in terminal 2, Ctrl+C in terminal 1.

### Upgrading an existing installation (e.g. after pulling the 2FA change)

```bash
cd backend
venv/bin/pip install -r requirements-dev.txt     # adds openpyxl, fpdf2
venv/bin/alembic upgrade head                    # migration 0013: two-factor columns + recovery-code table
sudo mysql < deploy/mysql_02_grants.sql          # gives hr_app access to the new table (MySQL only)
cd ../frontend && npm ci                         # adds the QR-code library
```

Every user then sets up the authenticator app at their next sign-in.

## First sign-in (each user)

Every account uses **two factors**. Install an authenticator app on your phone first (Google Authenticator,
Microsoft Authenticator, FreeOTP, …).

1. Enter the username and the initial password printed by `app.seed`, then click *Sign in*.
2. First time only: scan the QR code with the app (or type the key shown under it), enter the 6-digit code,
   click *Verify*, and **write down the 8 recovery codes** (shown once; each works once if you lose the phone).
3. Every later sign-in: password, then the current 6-digit code from the app.

Lost the phone and the recovery codes? Another admin uses *Users → Reset 2FA*, or on the server, from
`backend/`: `venv/bin/python -m tools.reset_mfa USERNAME` (audit-logged); the user enrols again.
For the demo, give each role its own entry in the authenticator app (e.g. `admin1`, `hr1`, `finance1`, `finance2`).
Lost the initial passwords? On the server, from `backend/`:
`venv/bin/python -m tools.reset_password admin1 hr1 finance1 finance2` prints new temporary ones (audit-logged;
each user must choose a new password at first sign-in). Users can also click *Forgot password?* on the sign-in
page; see [docs/PASSWORD_RESET.md](docs/PASSWORD_RESET.md).

Import employees from a CSV (server console, from `backend/`):
`venv/bin/python -m tools.import_employees_csv FILE.csv --dry-run`, then without `--dry-run`.
See the top of `backend/tools/import_employees_csv.py` for the column mapping.

Create more accounts in the Admin dashboard → *Users* (password ≥ 8 characters with an uppercase
letter, a lowercase letter and a digit).

## How to test the three roles

A complete walkthrough (about 10 minutes) that touches every feature. Use a separate browser profile or
sign out between roles.

**Administrator (`admin1`)**
1. *Departments*: add `CS` "Computer Science" and `MATH` "Mathematics"; rename one; try adding `CS` again (error).
2. *Users*: create `hr2` (try a short password first → rejected), change its role, deactivate it.
3. *Roles & permissions*: your own ADMIN role is locked; open HR_OFFICER to see its permissions.
4. *Audit log*: filter Result = FAILURE / DENIED; see logins, failed logins and your signed changes.
5. Check: there is no Employees or Payroll tab; the admin never sees salaries or personal data.

**HR Officer (`hr1`)**
1. *Employees*: register an employee with national ID, phone, bank account; try an invalid e-mail (error).
2. Edit the employee (status ON_LEAVE, phone); *View* opens the full record (this access is audit-logged).
3. You see the national ID but **never** the bank account (HR may write it, not read it).
4. *Contracts*: add a contract, then *End* or *Terminate* it.
5. *Salary (read-only)*: rates are visible but cannot be changed.

**Finance Officer (`finance1`)**
1. *Salary rates*: give the employee a monthly rate, e.g. 5000.00 from 2026-01-01.
2. *Allowances, bonuses, overtime, deductions*: add Housing 300.50 (recurring), a BONUS 100 for `2026-11`,
   OVERTIME 8 h × 31.25 for `2026-11`, a DEDUCTION 250.25 (recurring); delete one item.
3. *Employees*: you see the bank account but **not** the national ID.
4. *Payroll runs*: type period `2026-11` (dates fill in), *Calculate*. Open *Records*:
   gross 5650.50 = 5000 + 300.50 + 100 + 250; net 5400.25 = 5650.50 − 250.25.
   No *Approve* button appears on your own run (separation of duties).

**Second Finance Officer (`finance2`)**
1. *Payroll runs*: *Approve*, then *Process* (click twice to confirm).
2. *Payment history*: the processed run, and the payroll history of one employee.

**Security checks you can show**
* Two factors: the correct password alone gives no session; a wrong 6-digit code is refused; the same code
  cannot be used twice; a recovery code works once. *Audit log* shows `auth.password`, `auth.mfa` FAILURE, `auth.login`.
* Wrong password 5× → account locked for 15 minutes; Admin → Users → *Reset password* unlocks it.
* HR cannot open payroll: the API answers 403 even when called by hand, and the attempt appears in the audit log as `access.denied`.
* In MySQL (`sudo mysql hrdb -e "SELECT HEX(national_id) FROM employees"`) personal data and all amounts are ciphertext;
  so is each user's 2FA secret (`SELECT username, HEX(totp_secret) FROM users`).
* A message changed after signing, or replayed, is rejected (401, `signature.invalid` / `signature.replay` in the audit log).

## Tests

```bash
cd backend && venv/bin/pytest -q                  # backend tests (SQLite)
set -a; . ./.env.mysql-test; set +a; venv/bin/pytest -q   # same tests against MySQL (after setup_mysql.sh)
cd ../frontend && npm run test:e2e                 # browser signing code + full UI test in Chromium
#   (no Playwright browser download? use an installed Chrome: CHROME_PATH=/usr/bin/google-chrome npm run test:e2e)
bash scripts/check_server.sh <server-ip> ca.pem    # deployment check from computer 2
```

Results: [docs/TESTING_REPORT.md](docs/TESTING_REPORT.md).

## Repository layout

```
backend/   app/ (FastAPI code)  migrations/ (Alembic)  tests/ (pytest)  deploy/ (MySQL, TLS, start, backup scripts)  tools/
frontend/  src/ (React)  scripts/ (e2e.mjs, ui_test.py, run_e2e.sh, check_server.sh)
docs/      documentation, screenshots from the automated UI run, database/schema.sql, test-results/
report/    put the Word report here (git-ignored; make_submission.sh packs it)
make_submission.sh   builds the WinRAR (or zip) archive for Teams
```

Secrets (`backend/.env`, `*.pem`, `backend/certs/`, backups) are git-ignored and must never be committed or shared.
