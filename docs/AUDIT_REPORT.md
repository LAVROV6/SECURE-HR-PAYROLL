# Project audit (27 Nov 2026)

Scope: every file in `backend/` and `frontend/`, configuration, tests, and the claims in the old README.
Nothing was taken on trust: each claim was re-run.

Severity: **Critical** prevents operation or is a serious vulnerability · **High** major function broken
or missing · **Medium** important gap · **Low** minor.

## Findings and their status

| # | Sev. | Finding | Status |
|---|---|---|---|
| 1 | Critical | The README's "53 tests passed" was false: **32 of 53 failed**. `deps.py` checked request timestamps with `time.time()` while tests control the clock through `security.now_ts()`. The signature check itself was correct in production, but the test suite could not prove anything | Fixed (one shared clock). 53/53 then passed |
| 2 | Critical | `backend/.env` was never loaded (config only read OS environment variables), and it contained the `.env.example` placeholder MySQL URL (`CHANGE_ME`, `/path/to/ca.pem`). The backend could not start against MySQL | Fixed: built-in `.env` loader; `deploy/setup_mysql.sh` writes real values |
| 3 | Critical | `deploy/mysql_setup.sql` could not work as written: it granted on `hrdb.*` and then tried `REVOKE UPDATE ON hrdb.audit_log` (MySQL cannot revoke part of a database-level grant), so the audit log stayed modifiable. It also used `<BACKEND_HOST>` placeholders and was marked untested | Replaced by `mysql_01_create.sql` + `mysql_02_grants.sql` (table-level grants, triggers) and an automated script |
| 4 | High | The test "every route declares a permission" checked **only `/health`**: the installed FastAPI version nests included routers, so the loop saw none of the 39 other routes | Fixed; plus a new test that calls all 31 protected endpoints with no token, unsigned, and every unauthorized role |
| 5 | High | No database migrations: tables were made with `create_all()` at start-up (marked TODO). The app account therefore needed CREATE rights | Alembic added (`migrations/`); start-up checks the schema; app account has no DDL rights |
| 6 | High | Overtime not implemented at all | OVERTIME pay items (hours × hourly rate), included in gross |
| 7 | High | Payroll "gross" was only the basic salary (allowances and bonuses were added after "gross"), contrary to the required formula. No breakdown per component | Records now store basic, allowances, bonuses, overtime, gross, deductions, net; formula documented and tested |
| 8 | High | Permissions `department:update` and `contract:update` existed but had no endpoint or UI. Departments, contracts and pay items could not be edited or deleted | Endpoints + UI for department rename/deactivate, contract end/terminate, pay-item delete, run cancel, admin password reset |
| 9 | High | A payroll period could be calculated twice (two active runs for the same month); a mistaken run could not be cancelled | 409 on duplicate period; cancel endpoint |
| 10 | Medium | Admin could edit their own role's permissions and change their own role (self-escalation / self-lock-out) | Blocked (409) and audited |
| 11 | Medium | `created_by` / `changed_by` / `approved_by` columns had no foreign keys | FKs to `users.id` |
| 12 | Medium | Weak input validation: date of birth any string, no e-mail check, blank names allowed, free-text contract type and period labels, no password policy for admin-created users | Validated in the backend (pydantic) and in the forms |
| 13 | Medium | Viewing decrypted personal data was not audited | `employee.read_sensitive` audit event |
| 14 | Medium | No TLS, firewall, two-computer instructions or tests | `make_certs.sh`, `start_backend.sh`, proxy with certificate verification, `check_server.sh`, deployment guide |
| 15 | Medium | Frontend: no edit for most employee fields, no loading indicators, confusing raw errors ("HTTP 403", "Forbidden"), browser `confirm()` pop-ups, no network-error message, run records showed no breakdown, no per-employee payroll history | All fixed (see change list) |
| 16 | Medium | Wrong `FIELD_MASTER_KEY` was only detected later as decryption errors on every record | Backend refuses to start with a clear message |
| 17 | Medium | No backup procedure | `deploy/backup_mysql.sh`, key backup guidance |
| 18 | Low | `npm run dev` listened on all network interfaces | Local only by default; `dev:lan` opt-in |
| 19 | Low | CORS did not allow DELETE; missing `X-Frame-Options`, `Referrer-Policy`, HSTS | Added |
| 20 | Low | Stray compiled file `backend/app/__init__.pyc`; `.gitignore` did not cover `.env.*`, certs, backups | Removed / extended |
| 21 | Low | `backend/README.md` referenced by the old README did not exist | Replaced by `docs/BACKEND_SETUP.md` |
| 22 | Low | `datetime.utcnow()` is deprecated in Python 3.12+ (works, prints warnings) | Fixed 8 Dec (see #32) |

### Second review (8 Dec 2026), against the course specification

| # | Sev. | Finding | Status |
|---|---|---|---|
| 23 | Critical | The specification requires **two-factor** user access control; 2FA had been removed (migration 0011) | Restored as TOTP (RFC 6238) with recovery codes and admin reset: migration 0013, `app/mfa.py`, 14 new backend tests, UI and e2e tests sign in with codes |
| 24 | High | `openpyxl` and `fpdf2` were imported (`app/exports.py`, `app/pdf.py`) but missing from `requirements.txt`: on a fresh install the backend did not start | Added to `requirements.txt` |
| 25 | Medium | First 2FA enrolment could show a different secret than the stored one when the setup request ran twice (React StrictMode in development) | Setup is idempotent until enrolment completes (`test_setup_is_idempotent_until_enrolment_completes`); the page calls it once |
| 26 | Low | `ui_test.py` expected a "12 characters" password message; the policy is 8 characters, so the UI test could not pass | Expectation corrected |
| 27 | Low | The backend tests had never been run against MySQL, and the UI test never with the least-privilege `hr_app` account | Both run: 176/176 and 26/26 + 12/12 on MySQL 8 (`docs/TESTING_REPORT.md`); `mfa_recovery_codes` grant added to `deploy/mysql_02_grants.sql` |
| 28 | Medium | Every `<select>` in a form (`Field` component) had an accessible name made of the label **plus all its options** ("RoleADMINHR_OFFICER…"), because the control sat inside its `<label>`. Screen readers announced every option as the field name; the UI test's exact match failed whenever the options had loaded first (intermittent failure of check 25) | `Field` names the control with `aria-labelledby` (label text only); 4/4 UI runs pass |
| 29 | Medium | Client refresh race: parallel requests that all got 401 (e.g. when the 15-minute access token expires while a page loads several lists) each sent the same single-use refresh token; the server treats the second use as theft and ends every session, so the user was signed out | One shared refresh in `api.js`; e2e check 11 (fails on the old client) |
| 30 | Low | Signing out revoked the signing key while the page's own requests were still running: they failed with 401, were logged as `signature.invalid`, and triggered useless refresh calls | `logout()` waits (max 5 s) for running requests; 401s while signing out are ignored; e2e check 12 |
| 31 | Low | Users page showed an empty *Role* list with no message if the roles could not be loaded | Error notice with *Retry*; the list is disabled until it has options |
| 32 | Low | Deprecation warnings: `datetime.utcnow()` (36 uses) and Starlette's test client with `httpx` | `app/clock.py` returns the same naive UTC value without the warning; `httpx2` in `requirements-dev.txt`; suites run with `-W error::DeprecationWarning` |

> **Later changes:** TOTP two-factor authentication was removed on 27 Nov 2026 (migration 0011) and
> **restored on 8 Dec 2026** (migration 0013) because the course specification requires two-factor access
> control; see SECURITY.md §1. Original note: TOTP two-factor authentication and recovery codes were removed at the
> owner's request (migration 0011). Mentions of them below describe the state at audit time.

## What was already good (verified, kept)

Argon2id hashing, TOTP with replay protection, single-use hashed recovery codes, refresh-token rotation
with reuse detection, per-column AES-256-GCM with associated data, blind index for national IDs,
request/response RSA signatures with nonce + timestamp replay protection, non-extractable WebCrypto keys,
append-only audit log in the ORM, separation of duties for payroll approval, idempotent run creation,
atomic payroll calculation.

## Not done / needs the user

* MySQL setup needs your sudo password: run `bash backend/deploy/setup_mysql.sh` (see `docs/MYSQL_SETUP.md`).
* A real two-computer test needs a second machine (the HTTPS path was tested over this laptop's LAN IP).
* `hr-payroll-project.zip` in the project root is an older copy of the project; it was not modified.
