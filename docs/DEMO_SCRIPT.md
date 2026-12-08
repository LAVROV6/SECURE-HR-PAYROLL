# Presentation demo script (29–30 Dec 2026)

About 12 minutes. Each step names the course requirement it proves. Practise it once end to end on both computers.

## The day before

* Computer 1 (server): `timedatectl` shows the clock synchronised; backend starts over HTTPS
  (`docs/DEPLOYMENT_TWO_COMPUTERS.md`); fresh demo data: `bash deploy/backup_mysql.sh` first, then load the CSV
  (`venv/bin/python -m tools.import_employees_csv FILE.csv`) or register 2–3 employees by hand.
* Computer 2 (client): `bash scripts/check_server.sh <server-ip> ca.pem` passes; frontend runs.
* Phone: authenticator app has entries for `admin1`, `hr1`, `finance1`, `finance2` (all enrolled).
  Keep each account's recovery codes on paper in case the phone dies.
* Have a terminal on Computer 1 ready with `sudo mysql hrdb`.
* Fallback if the network fails: run everything on Computer 1 (`README.md` quick start) and say so.

## 1. Architecture (1 min): "distributed, at least two computers"

Show the diagram from the report: Computer 2 (browser + React client) → HTTPS/TLS 1.3 → Computer 1
(FastAPI + MySQL 8, bound to localhost only). Point at the two machines on the desk.

## 2. Two-factor access control (2 min): "user access control (two-factor)"

1. On Computer 2, sign in as `hr1` with the password: the code page appears, no data yet.
2. Type a wrong code: *Invalid code*.
3. Type the code from the phone: the HR dashboard opens.
4. (Optional) Sign out and use a recovery code once; show that it is refused the second time.

## 3. Three roles, RBAC (3 min): "at least three user roles"

* **HR** (`hr1`): register an employee (national ID, phone, bank account). The national ID is visible,
  the bank account is **not** (HR may write it, not read it).
* **Finance** (`finance1`): set a salary 5000, add an allowance, calculate period `2026-12`. The bank account
  is visible, the national ID is not. No *Approve* button on your own run (separation of duties).
* **Finance 2** (`finance2`): approve and process the run; open the payslip PDF.
* **Admin** (`admin1`): no Employees or Payroll tab; *Users* shows the 2FA column and *Reset 2FA*.

## 4. Symmetric encryption of records (2 min): "encryption by any symmetric cipher"

On Computer 1:

```sql
SELECT employee_number, HEX(LEFT(national_id,16)), HEX(LEFT(bank_account,16)) FROM employees;
SELECT employee_id, HEX(amount) FROM employee_salary_rates;
SELECT username, HEX(LEFT(totp_secret,16)) FROM users;
```

Explain: AES-256-GCM, one key per purpose derived from `FIELD_MASTER_KEY`, random 96-bit nonce per value,
the column name as associated data (a value copied to another column fails to decrypt).

## 5. RSA digital signatures (2 min): "transmitted messages protected by RSA signatures"

* Browser developer tools → Network → any API call: headers `X-Signature`, `X-Key-Id`, `X-Nonce`,
  `X-Timestamp`; response header `X-Server-Signature`.
* Explain: per-session RSA key made in the browser (WebCrypto, private key not exportable), SHA-256 over
  method, path, timestamp, nonce, body hash and user id; the server verifies, and signs every response,
  which the browser verifies before using it.
* Admin → Audit log, filter Result = DENIED: `signature.invalid` / `signature.replay` entries from the tests,
  or run `cd backend && venv/bin/pytest -q tests/test_signatures.py` live (11 tests: tampered body, path,
  replay, stale timestamp, wrong key all rejected).

## 6. Audit and tests (1 min)

* Audit log: `auth.password`, `auth.mfa` FAILURE, `auth.login`, `access.denied`, signed approvals.
* `UPDATE audit_log SET action='x' WHERE id=1;` → `ERROR 1644: audit_log is append-only`.
* Test summary slide: backend 176 tests (SQLite and MySQL), 12 signing e2e checks, 26 UI checks.

## 7. Questions: likely ones

* *Why TOTP and not SMS?* No phone network or paid gateway needed, works offline, standard RFC 6238.
* *What if the master key leaks?* All encrypted columns are readable; it lives only in `backend/.env`
  (mode 600) and an offline backup. Key rotation is listed as future work.
* *What stops a replayed request?* Each nonce is stored and accepted once; timestamps older than 120 s are refused.
* *Why can't HR read the bank account?* Field-level permission `employee:read_bank` only for Finance.
