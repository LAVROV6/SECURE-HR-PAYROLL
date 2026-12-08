# Database schema

The full MySQL DDL (all 29 tables, keys, constraints and the audit triggers) is in
[database/schema.sql](database/schema.sql), dumped from a database migrated to the latest revision.

Defined in `backend/app/models.py`, created by the Alembic migration
`backend/migrations/versions/0001_initial_schema.py`. 🔒 = AES-256-GCM ciphertext (MySQL type `BLOB`).

```
roles ──< role_permissions >── permissions
  │
  └──< users
         │  ├──< user_public_keys          request_nonces (replay protection)
         │  └──< refresh_tokens            audit_log (append-only, no FK on purpose)
         │
 departments ──< employees ──< employment_contracts
                    │     ├──< employee_salary_rates
                    │     ├──< pay_items
                    │     └──< payroll_records >── payment_runs
 (created_by / changed_by / approved_by columns reference users.id)
```

## Security and accounts

| Table | Columns (key ones) | Constraints |
|---|---|---|
| `roles` | id, name | name UNIQUE |
| `permissions` | id, code (e.g. `payroll_run:approve`) | code UNIQUE |
| `role_permissions` | role_id, permission_id | PK(role_id, permission_id), FKs |
| `users` | id, username, password_hash (Argon2id), role_id, is_active, failed_count, locked_until, last_login_at, created_at, must_change_password, employee_id, totp_secret 🔒 (2FA secret), totp_enabled, totp_last_step (replay protection) | username UNIQUE, FK role |
| `mfa_recovery_codes` | id, user_id, code_hash (HMAC-SHA256), used_at, created_at | FK user, index user_id. Single use: `used_at` is set when a code is spent |
| `user_public_keys` | id, user_id, key_id, public_key_pem, device_label, created_at, revoked_at | key_id UNIQUE, FK user |
| `request_nonces` | nonce, key_id, seen_at | nonce PK (each nonce accepted once), index seen_at |
| `refresh_tokens` | id, user_id, token_hash (SHA-256), expires_at, revoked_at | token_hash UNIQUE, FK user |
| `audit_log` | id, event_time, user_id, username_attempted, role_at_time, action, resource_type, resource_id, result (SUCCESS/FAILURE/DENIED), failure_reason, source_ip, details (JSON), signature_key_id, request_signature | indexes on event_time, user_id, action. No FK, so history survives user changes. Append-only triggers on MySQL |

## HR

| Table | Columns | Constraints |
|---|---|---|
| `departments` | id, code, name, is_active | code UNIQUE |
| `employees` | id, employee_number, first_name, last_name, email, category (ACADEMIC/ADMINISTRATIVE/TECHNICAL), department_id, status (ACTIVE/ON_LEAVE/SUSPENDED/TERMINATED), hire_date, national_id 🔒, national_id_hash (HMAC blind index), date_of_birth 🔒, phone 🔒, address 🔒, bank_account 🔒, created_by, created_at | employee_number UNIQUE, national_id_hash UNIQUE, FK department, FK created_by→users |
| `employment_contracts` | id, employee_id, contract_type (PERMANENT/FIXED_TERM/PART_TIME/VISITING), position_title, start_date, end_date, status (ACTIVE/ENDED/TERMINATED), created_by | FK employee, FK created_by |

## Payroll

| Table | Columns | Constraints |
|---|---|---|
| `employee_salary_rates` | id, employee_id, amount 🔒 (monthly basic), effective_from, effective_to, reason, changed_by | FK employee, FK changed_by. Adding a new rate closes the previous open one |
| `pay_items` | id, employee_id, kind (ALLOWANCE/BONUS/OVERTIME/DEDUCTION), name, amount 🔒, hours 🔒, hourly_rate 🔒, period_label (`YYYY-MM`, NULL = every month), created_by | FK employee, FK created_by |
| `payment_runs` | id, period_label, start_date, end_date, status (CALCULATED/APPROVED/PROCESSED/CANCELLED), idempotency_key, created_by, approved_by, created_at, approved_at, processed_at, total_net 🔒 | idempotency_key UNIQUE, FKs to users. At most one non-cancelled run per period (checked in code) |
| `payroll_records` | id, run_id, employee_id, basic 🔒, allowances 🔒, bonuses 🔒, overtime 🔒, additions 🔒, gross 🔒, deductions 🔒, net 🔒 | UNIQUE(run_id, employee_id), FKs |

Payroll records are a **snapshot**: later changes to rates or pay items never change a past run.

## Payroll formula (implemented in `backend/app/routers/finance.py`)

For each ACTIVE employee who has a salary rate valid in the run period:

```
basic       = monthly salary rate in force in the period
allowances  = Σ ALLOWANCE items (recurring, or labelled with this period)
bonuses     = Σ BONUS items     (same rule)
overtime    = Σ OVERTIME items  (same rule; each item = hours × hourly_rate)
gross       = basic + allowances + bonuses + overtime
deductions  = Σ DEDUCTION items (same rule)
net         = gross − deductions
```

All amounts are `Decimal`, rounded to 0.01. **No tax, social-security or other statutory rule is
applied automatically**, because those rules are country-specific and must come from verified sources.
Enter them as DEDUCTION items (recurring or per period). Example verified by
`test_full_payroll_formula_with_overtime`: 5000.00 + 300.50 + 100.00 + (8 h × 31.25) = 5650.50 gross,
− 250.25 = 5400.25 net.

Run life cycle: `CALCULATED` → (other Finance officer) `APPROVED` → `PROCESSED` (paid).
A `CALCULATED` run can be `CANCELLED` and the period recalculated.
