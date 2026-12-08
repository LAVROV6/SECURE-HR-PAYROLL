# API reference

Base path `/api/v1`. JSON in and out. Every response carries `X-Server-Signature`.

**Protected endpoints** need all of:
`Authorization: Bearer <access token>`, `X-Key-Id`, `X-Timestamp` (unix seconds), `X-Nonce` (≤ 64 chars,
unique), `X-Signature` (base64 RSA signature, see `docs/SECURITY.md` §4), plus the listed permission.
The reference client implementations are `frontend/src/lib/api.js` (browser) and
`backend/tools/signed_client.py` (Python).

Error codes: `401` not signed in / bad or replayed signature, `403` missing permission,
`404` not found, `409` conflict (duplicate, wrong state), `422` invalid input (body lists the fields),
`429` too many login attempts.

## Public (no signature)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | `{"status":"ok","database":"ok"}` or 503 |
| GET | `/auth/server-key` | server RSA public key (PEM) |
| POST | `/auth/login` | factor 1: `{username, password}` → `{mfa_required: true, mfa_enrolled, mfa_token}` (no session yet) |
| POST | `/auth/mfa/setup` | first sign-in only: `{mfa_token}` → `{secret (Base32), otpauth_uri, issuer, digits, period}`; 409 when already enrolled |
| POST | `/auth/mfa/verify` | factor 2: `{mfa_token, code}` or `{mfa_token, recovery_code}` → `{access_token, refresh_token, token_type, role, username, permissions, must_change_password}` (+ `recovery_codes` once at enrolment, `recovery_codes_left` after using one) |
| POST | `/auth/refresh` | `{refresh_token}` → new token pair (rotation) |
| POST | `/auth/keys` | (Bearer access) `{public_key_pem, device_label}` → `{key_id}` |
| POST | `/auth/keys/{key_id}/revoke` | (Bearer access) revoke own signing key |
| POST | `/auth/logout` | (Bearer access) revoke refresh tokens |
| POST | `/auth/password-reset` | `{username, public_key_pem}` (RSA ≥ 2048) → `{request_id, key_fingerprint}`. Same answer for unknown users |
| POST | `/auth/password-reset/status` | `{request_id}` → `{status}`; when approved, once: `{encrypted_password (base64 RSA-OAEP-SHA256), algorithm}` |
| POST | `/auth/change-password` | (signed) `{current_password, new_password}`. Clears `must_change_password` |

## Protected

| Method | Path | Permission | Body / notes |
|---|---|---|---|
| GET | `/me` | `department:read` | current user, role, permissions |
| POST | `/users` | `user:create` | `{username, password, role}`. Password ≥ 8 chars with upper, lower, digit |
| GET | `/users` | `user:read` | |
| PATCH | `/users/{user_id}` | `user:update` | `{role?, is_active?}`. Not on yourself |
| POST | `/users/{user_id}/reset-password` | `user:update` | `{password}`. Temporary: unlocks the account, ends sessions, forces a change at next login |
| POST | `/users/{user_id}/reset-mfa` | `user:reset_mfa` | removes the user's 2FA secret and recovery codes, ends sessions; they enrol again at next sign-in. Not on yourself |
| GET | `/password-reset-requests?status=PENDING` | `user:read` | forgot-password requests with key fingerprints |
| POST | `/password-reset-requests/{id}/approve` | `user:update` | `{password, fingerprint_verified: true}` |
| POST | `/password-reset-requests/{id}/reject` | `user:update` | |
| GET | `/roles` | `role:read` | roles with permissions + catalogue |
| PUT | `/roles/{role_id}/permissions` | `role:update` | `{permissions: [...]}`. Not your own role |
| POST | `/departments` | `department:create` | `{code, name}` |
| PATCH | `/departments/{dept_id}` | `department:update` | `{name?, is_active?}` |
| GET | `/departments` | `department:read` | |
| GET | `/audit-logs?action=&result=&limit=` | `audit_log:read` | newest first, max 500 |
| POST | `/employees` | `employee:create` | `{employee_number, first_name, last_name, category, department_id, email?, hire_date?, national_id?, date_of_birth?, phone?, address?, bank_account?}` |
| GET | `/employees?limit=&offset=` | `employee:read` | PII only with `employee:read_pii`, bank only with `employee:read_bank` |
| GET | `/employees/{emp_id}` | `employee:read` | audit-logged when sensitive fields are returned |
| PATCH | `/employees/{emp_id}` | `employee:update` | any of first/last name, email, category, department_id, status, phone, address, bank_account |
| POST | `/employees/{emp_id}/contracts` | `contract:create` | `{contract_type, start_date, end_date?, position_title?}` |
| GET | `/employees/{emp_id}/contracts` | `contract:read` | |
| PATCH | `/contracts/{contract_id}` | `contract:update` | `{position_title?, end_date?, status?}` (ACTIVE/ENDED/TERMINATED) |
| POST | `/employees/{emp_id}/salary-rates` | `salary_rate:create` | `{amount, effective_from, effective_to?, reason?}` |
| GET | `/employees/{emp_id}/salary-rates` | `salary_rate:read` | |
| POST | `/employees/{emp_id}/pay-items` | `pay_item:create` | `{kind, name, amount, period_label?}`; for OVERTIME `{hours, hourly_rate}` instead of amount |
| GET | `/employees/{emp_id}/pay-items` | `pay_item:read` | |
| DELETE | `/pay-items/{item_id}` | `pay_item:delete` | past runs are unaffected |
| POST | `/payroll/runs` | `payroll_run:create` | `{period_label: "YYYY-MM", start_date, end_date, idempotency_key}`. Atomic; 409 if the period already has a run |
| GET | `/payroll/runs` | `payroll_run:read` | |
| GET | `/payroll/runs/{run_id}/records` | `payroll_run:read` | basic, allowances, bonuses, overtime, gross, deductions, net per employee |
| GET | `/employees/{emp_id}/payroll-records` | `payroll_run:read` | one employee's history |
| POST | `/payroll/runs/{run_id}/approve` | `payroll_run:approve` | not by the creator (403) |
| POST | `/payroll/runs/{run_id}/process` | `payroll_run:process` | only APPROVED runs |
| POST | `/payroll/runs/{run_id}/cancel` | `payroll_run:cancel` | only CALCULATED runs |

This table matches the code: `tests/test_rbac.py::test_every_protected_endpoint_enforces_auth_signature_and_role`
iterates over every route and checks the permission each one declares.
