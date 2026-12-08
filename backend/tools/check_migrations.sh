#!/usr/bin/env bash
# Applies all migrations to a fresh SQLite database, checks they match the models, then tests the
# upgrade path from revision 0001 WITH DATA (roles/users seeded first) to make sure nothing is lost.
set -euo pipefail
cd "$(dirname "$0")/.."
T=$(mktemp -d); trap 'rm -rf $T' EXIT
export HR_SKIP_DOTENV=1 JWT_SECRET=$(python3 -c "print('m'*40)")
export FIELD_MASTER_KEY=$(python3 -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")
export DATABASE_URL=sqlite:///$T/a.db
venv/bin/alembic upgrade head >/dev/null 2>&1 && venv/bin/alembic check
export DATABASE_URL=sqlite:///$T/b.db
venv/bin/alembic upgrade 0001 >/dev/null 2>&1
venv/bin/python - <<'PY'
from app.db import SessionLocal
from app.models import Base
from app.seed import create_user, seed_roles
from sqlalchemy import text
db = SessionLocal()
# seed with the permission set that existed at revision 0001
from app import permissions
db.execute(text("insert into roles (name) values ('ADMIN'),('HR_OFFICER'),('FINANCE_OFFICER')"))
db.execute(text("insert into permissions (code) values ('user:read')"))
db.execute(text("insert into role_permissions values (1,1)"))
db.execute(text("insert into users (username,password_hash,role_id,is_active,failed_count,totp_enabled,totp_last_step) values ('keepme','x',1,1,0,0,0)"))
# a PROCESSED run with one record (ciphertext columns get placeholder bytes; the migrations never decrypt them)
db.execute(text("insert into departments (code,name,is_active) values ('D1','Dept',1)"))
db.execute(text("insert into employees (employee_number,first_name,last_name,category,department_id,status) values ('E1','A','B','ACADEMIC',1,'ACTIVE')"))
db.execute(text("insert into payment_runs (period_label,start_date,end_date,status,idempotency_key,created_by) values ('2026-01','2026-01-01','2026-01-31','PROCESSED','k-legacy-1',1)"))
db.execute(text("insert into payroll_records (run_id,employee_id,basic,allowances,bonuses,overtime,additions,gross,deductions,net) values (1,1,x'00',x'00',x'00',x'00',x'00',x'00',x'00',x'00')"))
db.commit()
PY
venv/bin/alembic upgrade head 2>&1 | grep -vE "^INFO" || true
venv/bin/python - <<'PY'
from app.db import SessionLocal
from sqlalchemy import text
db = SessionLocal()
assert db.execute(text("select count(*) from users where username='keepme'")).scalar() == 1, "data lost"
assert db.execute(text("select count(*) from role_permissions")).scalar() > 1, "permissions not granted"
assert db.execute(text("select reference from payments")).scalar() == "PAY-2026-01-R0001-E00001", "payments not back-filled"
assert db.execute(text("select department_id from payroll_records")).scalar() == 1, "department not back-filled"
assert db.execute(text("select count(*) from employment_events where event_type='HIRED'")).scalar() == 1
assert db.execute(text("select count(*) from roles where name='EMPLOYEE'")).scalar() == 1, "EMPLOYEE role missing"
cols = [r[1] for r in db.execute(text("pragma table_info(users)"))]
assert {"totp_secret", "totp_enabled", "totp_last_step"} <= set(cols), "2FA columns not restored (0013)"
assert db.execute(text("select totp_enabled from users where username='keepme'")).scalar() == 0, "user must re-enrol"
assert db.execute(text("select count(*) from role_permissions rp join permissions p on p.id=rp.permission_id "
                       "join roles r on r.id=rp.role_id where p.code='user:reset_mfa' and r.name='ADMIN'")).scalar() == 1
print("upgrade from 0001 with data: OK (rows kept, permissions granted, payments/departments/history back-filled, "
      "2FA removed by 0011 and restored by 0013)")
PY
