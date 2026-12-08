# Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Backend: `Database schema missing: run alembic upgrade head` | tables not created | `cd backend && venv/bin/alembic upgrade head` |
| Backend: `ModuleNotFoundError: No module named 'openpyxl'` (or `fpdf`) | installed from an older `requirements.txt` | `venv/bin/pip install -r requirements-dev.txt` |
| Sign-in: "Invalid code" although the app shows a fresh code | server or phone clock is off by more than ~30 s, or the code was already used | `timedatectl` on the server (`sudo timedatectl set-ntp true`); phone on automatic time; wait for the next code |
| Sign-in: lost phone and recovery codes | - | another admin: *Users → Reset 2FA*; or on the server `venv/bin/python -m tools.reset_mfa USERNAME` |
| 2FA after upgrading: `SELECT command denied ... table 'mfa_recovery_codes'` | grants not re-applied after migration 0013 | `sudo mysql < deploy/mysql_02_grants.sql` |
| Sign-in: "Sign-in expired or not allowed" on the code page | more than 5 minutes between password and code, or the account got locked | sign in again from the password |
| Backend: `FIELD_MASTER_KEY does not match the data in the database` | wrong/changed key in `.env` | restore the original `FIELD_MASTER_KEY` from your backup (`.env.bak-*`). **Do not** generate a new one: data encrypted with the old key would be lost |
| Backend: `FIELD_MASTER_KEY is not set` / `JWT_SECRET must be set` | `.env` missing or incomplete | see `docs/BACKEND_SETUP.md` §3 |
| `Access denied for user 'hr_app'@'localhost'` | password in `.env` differs from MySQL | rerun `bash deploy/setup_mysql.sh` (rotates and rewrites passwords) |
| `Can't connect to local MySQL server through socket` | MySQL stopped | `sudo systemctl start mysql`; `systemctl status mysql` |
| `alembic upgrade head`: `CREATE command denied` | ran with the app account | make sure `MIGRATION_DATABASE_URL` (hr_migrator) is in `.env` |
| Backend start: `address already in use` | another backend is still running | stop it (Ctrl+C in its terminal) or `sudo ss -ltnp \| grep 8443` to find it |
| Browser: "Cannot reach the server" | backend not running, wrong `BACKEND_URL`, firewall | run `bash scripts/check_server.sh <ip> ca.pem` on computer 2 |
| Vite terminal: `unable to verify the first certificate` | `NODE_EXTRA_CA_CERTS` not set or wrong file | start with `NODE_EXTRA_CA_CERTS=$PWD/ca.pem`, using the `ca.pem` from computer 1's `backend/certs/` |
| Vite: `Hostname/IP does not match certificate's altnames` | certificate made for another IP | on computer 1: `bash deploy/make_certs.sh <current-ip>` and restart the backend |
| `check_server.sh`: HTTPS fails, ping works | ufw blocks computer 2's IP, or backend bound to another IP | `sudo ufw status`; the rule must allow computer 2's **current** IP to port 8443 |
| Login: "Invalid credentials" with the right password | account locked (5 failures → 15 min) or deactivated | wait 15 minutes, or Admin → Users → Reset password (also unlocks) |
| Every request fails with "Invalid or missing message signature" | computer clocks differ by > 2 minutes | enable time sync on both computers: `sudo timedatectl set-ntp true` |
| Lost / forgotten password | – | an admin uses Users → Reset password; for lost seed passwords run `venv/bin/python -m tools.reset_password <user>` on the server (from `backend/`) |
| Reloading the page logged me out | by design (keys only in memory) | sign in again |
| "Too many attempts" | 10 logins/minute from one IP | wait one minute |
| Payroll run: "Period … already has a run" | one run per month | cancel the existing CALCULATED run first, or pick another period |
| Payroll run includes nobody | no ACTIVE employee has a salary rate valid in the period | Finance → Salary rates |
| `npm ci` fails | Node too old | `node --version` must be ≥ 18 (see `docs/FRONTEND_SETUP.md`) |
| `pytest` refuses: "non-test database" | `TEST_DATABASE_URL` points at a real database | tests only run on a database whose name ends in `_test` |

Logs: the backend terminal prints one line per request. Security events are in Admin → Audit log
(or `sudo mysql hrdb -e "SELECT * FROM audit_log ORDER BY id DESC LIMIT 20\G"`).
