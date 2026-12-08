# MySQL 8 installation and configuration (Computer 1)

MySQL runs on **Computer 1**, the same machine as the backend. The backend talks to it through a
**Unix socket** (a local file, `/var/run/mysqld/mysqld.sock`), so the database is never reachable over
the network. Computer 2 never talks to MySQL. It only talks to the backend over HTTPS.

## 1. Install MySQL (once)

Open a terminal (Ctrl+Alt+T):

```bash
sudo apt update
sudo apt install -y mysql-server
sudo systemctl enable --now mysql      # start now and at every boot
mysql --version                        # expect 8.x (Ubuntu 26.04 ships 8.4)
```

Check that MySQL only listens locally (this is the Ubuntu default):

```bash
sudo grep -E '^\s*(bind-address|mysqlx-bind-address)' /etc/mysql/mysql.conf.d/mysqld.cnf
# expected: bind-address = 127.0.0.1   and   mysqlx-bind-address = 127.0.0.1
sudo ss -ltnp | grep -E ':3306|:33060'   # must show 127.0.0.1:3306, never 0.0.0.0:3306
```

If you see `0.0.0.0`, edit the file (`sudo nano /etc/mysql/mysql.conf.d/mysqld.cnf`), set both lines to
`127.0.0.1`, and run `sudo systemctl restart mysql`.

## 2. Create the database, accounts, tables and permissions (one command)

The backend must already be installed (`docs/BACKEND_SETUP.md`, steps 1–2). Then:

```bash
cd backend    # from the project root
bash deploy/setup_mysql.sh
```

It asks for **your Ubuntu password** (for `sudo mysql`). What it does, step by step:

| Step | Action | Run as |
|---|---|---|
| 1 | Creates databases `hrdb` (real data) and `hrdb_test` (automated tests only), and the accounts below with **random passwords** | MySQL root (`sudo mysql`) |
| 2 | Backs up `backend/.env` to `.env.bak-<date>`, then writes `DATABASE_URL` and `MIGRATION_DATABASE_URL`. It creates `FIELD_MASTER_KEY` / `JWT_SECRET` only if missing (existing keys are kept) | you |
| 3 | `alembic upgrade head`: creates all tables, foreign keys, unique indexes | `hr_migrator` |
| 4 | Table-level grants and append-only triggers on `audit_log` (`deploy/mysql_02_grants.sql`) | MySQL root |
| 5 | Connects as `hr_app` and proves it **cannot** create tables | `hr_app` |

The accounts:

| Account | Can do | Used by |
|---|---|---|
| `hr_migrator@localhost` | create/alter/drop tables in `hrdb` | `alembic upgrade head` only |
| `hr_app@localhost` | SELECT/INSERT/UPDATE on the app tables; DELETE only on `request_nonces`, `pay_items`, `role_permissions`, `attendance_records`; `approval_events`: SELECT + INSERT only; **audit_log: SELECT + INSERT only** | the running backend |
| `hr_test@localhost` | everything, but only on `hrdb_test` | `pytest` against MySQL |

Running the script again is safe. Data is kept and the three passwords are rotated.

## 3. Create the roles and the demo accounts

```bash
venv/bin/python -m app.seed
```

This prints four accounts (`admin1`, `hr1`, `finance1`, `finance2`) with **random initial passwords**.
Write them down; they are only stored as Argon2id hashes.

## 4. Check that it worked

```bash
sudo mysql -e "SHOW GRANTS FOR 'hr_app'@'localhost';"
sudo mysql hrdb -e "SHOW TABLES; SHOW TRIGGERS;"
sudo mysql hrdb -e "SELECT username, totp_enabled, HEX(LEFT(totp_secret,16)) FROM users;"   # 2FA secrets: ciphertext
# after an employee was registered: personal data is unreadable ciphertext
sudo mysql hrdb -e "SELECT employee_number, HEX(LEFT(national_id,16)) FROM employees;"
```

Prove that the audit log cannot be changed even by the MySQL administrator through normal SQL:

```bash
sudo mysql hrdb -e "UPDATE audit_log SET action='x' WHERE id=1;"
# ERROR 1644 (45000): audit_log is append-only
```

## 5. Run the whole test suite against MySQL

```bash
cd backend
set -a; . ./.env.mysql-test; set +a       # loads TEST_DATABASE_URL (hr_test -> hrdb_test)
venv/bin/pytest -q
```

The test configuration refuses to run against any database whose name does not end in `_test`.

## 6. Backup and restore

```bash
bash deploy/backup_mysql.sh                      # writes backend/backups/hrdb-<date>.sql (mode 600)
sudo mysql hrdb < backups/hrdb-<date>.sql        # RESTORE: replaces the current data
```

Sensitive columns stay encrypted inside the dump. **The dump is useless without `FIELD_MASTER_KEY`**,
so keep a copy of `backend/.env` in a different safe place (for example an encrypted USB stick).

## Schema changes later

Change `app/models.py`, then:

```bash
venv/bin/alembic revision --autogenerate -m "describe the change"   # review the generated file!
venv/bin/alembic upgrade head
sudo mysql < deploy/mysql_02_grants.sql     # only if a NEW table was added (add a GRANT line for it first)
```
