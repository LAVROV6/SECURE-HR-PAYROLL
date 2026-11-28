# Backend setup (Computer 1)

The backend is a Python FastAPI application in `backend/`. All commands are for Ubuntu and run in a
normal terminal (Ctrl+Alt+T). Replace `~/ACCOUNTING_SUBSYSTEM` with the folder where you cloned the project.

## 1. Install system packages (once)

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip openssl curl
python3 --version     # 3.11 or newer (tested with 3.14)
```

## 2. Create the Python environment and install dependencies (once)

```bash
cd ~/ACCOUNTING_SUBSYSTEM/backend
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt     # app + test tools
venv/bin/playwright install chromium             # only needed for the browser UI test
```

`requirements.txt` holds what the server needs; `requirements-dev.txt` adds `pytest`, `httpx` and `playwright`.

## 3. Database and secrets

* **Real use / the project demo:** follow `docs/MYSQL_SETUP.md`. `deploy/setup_mysql.sh` writes
  everything into `backend/.env`.
* **Quick trial without MySQL (SQLite file):**
  ```bash
  cp .env.example .env
  nano .env       # set DATABASE_URL=sqlite:///./dev.db, delete the MIGRATION_DATABASE_URL line,
                  # and paste the two keys printed by:
  python3 -c "import os,base64;print('FIELD_MASTER_KEY='+base64.b64encode(os.urandom(32)).decode())"
  python3 -c "import secrets;print('JWT_SECRET='+secrets.token_urlsafe(48))"
  chmod 600 .env
  venv/bin/alembic upgrade head
  ```

`backend/.env` is read automatically at start-up. Variables already set in the environment win.
**Back up `FIELD_MASTER_KEY`**: without it the encrypted columns can never be decrypted.

## 4. Create the accounts

```bash
venv/bin/python -m app.seed
```

Output (passwords are random each time):

```
created admin1    (ADMIN          ) initial password: Init-....-9a
created hr1       (HR_OFFICER     ) initial password: ...
created finance1  (FINANCE_OFFICER) initial password: ...
created finance2  (FINANCE_OFFICER) initial password: ...
```

Running it again does not change existing users. More users are created later in the Admin dashboard.

## 5. Start the backend

Development (one computer, together with `npm run dev` on the same machine):

```bash
cd ~/ACCOUNTING_SUBSYSTEM/backend
venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Two-computer deployment (HTTPS on the LAN): see `docs/DEPLOYMENT_TWO_COMPUTERS.md`
(`bash deploy/start_backend.sh <computer-1-ip>`).

You should see `HR backend ready: database=mysql+pymysql://hr_app:***@localhost/hrdb ...`.
Check it from another terminal:

```bash
curl http://127.0.0.1:8000/api/v1/health        # {"status":"ok","database":"ok"}
```

On first start the backend creates its RSA signing key `server_rsa_private.pem` (permissions 600).

Start-up refuses to run, with a clear message, if:
* the tables do not exist (run `venv/bin/alembic upgrade head`);
* `FIELD_MASTER_KEY` does not match the data already in the database (wrong or lost key);
* `FIELD_MASTER_KEY` / `JWT_SECRET` are missing or too short.

## 6. Stop the backend safely

Press **Ctrl+C** in the terminal where it runs. Uvicorn finishes the requests in progress and closes
database connections. Every database change is committed in a transaction, so a stop never leaves
half-written records. MySQL itself keeps running (`sudo systemctl stop mysql` stops it).

## 7. Run the backend tests

```bash
cd ~/ACCOUNTING_SUBSYSTEM/backend
venv/bin/pytest -q                                          # in-memory SQLite (about 4-5 minutes)
set -a; . ./.env.mysql-test; set +a; venv/bin/pytest -q     # the same tests against MySQL hrdb_test
```

## Configuration reference (`backend/.env`)

| Variable | Meaning | Default |
|---|---|---|
| `DATABASE_URL` | app database account | `sqlite:///./dev.db` |
| `MIGRATION_DATABASE_URL` | schema-owner account for Alembic | falls back to `DATABASE_URL` |
| `FIELD_MASTER_KEY` | 32-byte base64 AES master key (**required**) | – |
| `JWT_SECRET` | ≥ 32 characters (**required**) | – |
| `SERVER_PRIVATE_KEY_PATH` | RSA response-signing key file | `./server_rsa_private.pem` |
| `SIGNATURE_REQUIRED` | require signed requests | `true` (never disable in a demo) |
| `CORS_ORIGINS` | comma-separated origins, only for direct browser access | empty |
| `ACCESS_TOKEN_MINUTES` / `REFRESH_TOKEN_DAYS` | token lifetimes | 15 / 7 |
| `LOGIN_RATE_LIMIT_PER_MIN` | login attempts per IP per minute | 10 |
| `MAX_FAILED_LOGINS` / `LOCKOUT_MINUTES` | account lock-out | 5 / 15 |
| `SIGNATURE_WINDOW_SECONDS` | allowed clock difference for signed requests | 120 |
