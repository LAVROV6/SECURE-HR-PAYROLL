# Security architecture

Every mechanism below is implemented in the code shown and covered by an automated test (named in brackets).

## 1. Authentication

| Mechanism | Implementation | Tests |
|---|---|---|
| Password hashing | Argon2id (`argon2-cffi` defaults), `app/security.py`. Unknown users are checked against a dummy hash so timing is the same | `test_wrong_password_fails_and_is_audited`, `test_unknown_user_same_error`, `test_admin_creates_user_with_password_policy` (hash starts with `$argon2id$`) |
| Password policy | ≥ 8 characters with an uppercase letter, a lowercase letter and a digit (every assigned or chosen password, `security.password_problem`) | `test_password_policy`, `test_admin_creates_user_with_password_policy` |
| Forgot password / temporary passwords | user requests a reset, admin assigns a temporary password that is delivered with RSA-OAEP (SHA-256, 2048-bit) to the requester's browser key and stored only as Argon2id; must be changed at first login. See [PASSWORD_RESET.md](PASSWORD_RESET.md) | `tests/test_password_reset.py` |
| Login | username + password only (two-factor authentication was removed on 27 Nov 2026; migration 0011). A correct password issues the access/refresh tokens and resets the failure counter | `test_password_login_issues_tokens_and_is_audited`, `test_successful_login_resets_failed_count`, `test_mfa_endpoints_removed` |
| JWT | HS256, `typ` claim checked, `exp` enforced. Access 15 min, refresh 7 days | `test_expired_access_token_rejected`, `test_forged_token_rejected`, `test_alg_none_token_rejected` |
| Refresh tokens | random, stored as SHA-256, rotated on every use. Reuse of an old token revokes all sessions (theft detection) | `test_refresh_rotation_and_reuse_detection` |
| Brute force | 10 login attempts/min per IP (HTTP 429); account locked 15 min after 5 failed passwords | `test_login_rate_limit`, `test_lockout_after_repeated_failures` |
| Session end | logout revokes refresh tokens and the signing key; deactivation / password reset end all sessions | `test_deactivated_user_loses_access`, `test_admin_password_reset_ends_sessions` |

## 2. Authorization (RBAC)

* Roles → permissions are stored in the database (`roles`, `permissions`, `role_permissions`) and read
  **on every request**. A change applies immediately.
* Every protected endpoint declares exactly one permission through `require_permission(...)`
  (`app/deps.py`). The frontend only hides buttons; the backend decides.
* Field-level rules: national ID / birth date / phone / address only with `employee:read_pii` (HR);
  bank account only with `employee:read_bank` (Finance). Admin sees no employee or salary data.
* Separation of duties: the Finance officer who calculates a payroll run cannot approve it.
* Admins cannot change their own role or their own role's permissions (no self-escalation or lock-out).
* Every denial is written to the audit log (`access.denied`).

Tests: `test_every_route_declares_a_permission`, `test_every_protected_endpoint_enforces_auth_signature_and_role`
(calls **all 31 protected endpoints**: no token → 401, unsigned → 401, wrong role → 403),
`test_forbidden_cells_return_403`, `test_field_level_visibility_by_permission`,
`test_creator_cannot_approve_but_other_finance_user_can`, `test_admin_cannot_change_own_role_or_own_role_permissions`,
`test_permission_change_takes_effect_immediately`, `test_denied_requests_are_audited`.

Default permission matrix (`app/permissions.py`):

| Permission | Admin | HR | Finance |
|---|:-:|:-:|:-:|
| user:create/read/update, role:read/update, audit_log:read | ✔ | | |
| department:create/update | ✔ | | |
| department:read | ✔ | ✔ | ✔ |
| employee:create/update, employee:read_pii, contract:create/update | | ✔ | |
| employee:read, contract:read, salary_rate:read | | ✔ | ✔ |
| employee:read_bank, salary_rate:create, pay_item:create/read/delete | | | ✔ |
| payroll_run:create/read/approve/process/cancel | | | ✔ |

## 3. Symmetric encryption (AES-256-GCM)

* `app/crypto.py`. One 256-bit master key (`FIELD_MASTER_KEY`, from `.env`, never in source code).
  A separate key is derived per column: `HMAC-SHA256(master, "enc:<table.column>")`.
* Each value: `version(1) | random 96-bit nonce | ciphertext | 128-bit GCM tag`. The column name is
  bound as associated data, so ciphertext copied into another column fails to decrypt.
* Encryption happens in the ORM type (`EncText`, `EncDecimal`) **before** the value leaves Python.
  The database only ever receives ciphertext. Decryption happens when the row is loaded, and the API
  returns a decrypted field only to roles allowed to see it.
* GCM tag is verified on every decryption; a modified byte raises `InvalidTag`.
* Encrypted columns: `employees.national_id, date_of_birth, phone, address, bank_account`;
  `employee_salary_rates.amount`; `pay_items.amount, hours, hourly_rate`; `payment_runs.total_net`;
  `payroll_records.basic, allowances, bonuses, overtime, additions, gross, deductions, net`.
* Duplicate national IDs are detected without decrypting, using a keyed blind index (HMAC-SHA256).

Tests: `test_sensitive_columns_are_ciphertext_in_database`, `test_payroll_record_amounts_are_encrypted`,
`test_tampered_ciphertext_fails_authentication`, `test_ciphertext_not_portable_between_columns`,
`test_duplicate_national_id_detected_via_blind_index`.

**Key loss is an operational risk.** If `FIELD_MASTER_KEY` is lost, encrypted data cannot be recovered
by anyone, including us. Mitigations:
1. Keep a copy of `backend/.env` offline (encrypted USB stick / password manager), separate from database backups.
2. The backend refuses to start if the key does not match the stored data (clear error instead of corrupt output).
3. Database backups (`deploy/backup_mysql.sh`) contain only ciphertext, so a stolen backup alone reveals nothing.

Not implemented: key rotation (re-encrypting all rows under a new key). The ciphertext has a version
byte so a rotation tool can be added later.

## 4. RSA digital signatures

| Direction | What is signed | Key | Where |
|---|---|---|---|
| Browser → server | `METHOD\npath?query\ntimestamp\nnonce\nSHA-256(body)\nuser_id` | per-session RSA-2048 key created in the browser, **non-extractable** | `frontend/src/lib/signing.js`, verified in `app/deps.py` |
| Server → browser | `status\nSHA-256(body)\nrequest-nonce` | server RSA-3072 key (`server_rsa_private.pem`, mode 600, never leaves Computer 1) | `app/main.py` middleware, verified in `frontend/src/lib/api.js` |

* Algorithm: RSASSA-PKCS1-v1_5 with SHA-256.
* The server's **public** key is fetched from `/api/v1/auth/server-key` over TLS. It can additionally be
  pinned in the frontend (`VITE_SERVER_KEY_SHA256`).
* Tampering: any change to method, path, query, body or user id breaks the signature → 401 + audit `signature.invalid`.
* Replay: timestamp must be within ±120 s, and each nonce is accepted once (`request_nonces`, unique
  key) → 401 + audit `signature.replay`. Including the request nonce in the response signature stops
  an old response from being replayed to the client.
* Non-repudiation: for sensitive actions (users, permissions, departments, employees, contracts, salary,
  pay items, payroll steps) the audit row stores the key id and the client's signature.

Tests: `test_signed_request_accepted`, `test_unsigned_request_rejected`, `test_tampered_body_rejected`,
`test_tampered_path_rejected`, `test_tampered_method_rejected`, `test_replayed_request_rejected`,
`test_stale_timestamp_rejected`, `test_other_users_key_rejected`, `test_revoked_key_rejected`,
`test_server_response_signature_verified_and_tamper_detected`, `test_signature_stored_for_sensitive_actions`,
and the browser-code checks 6–8 in `frontend/scripts/e2e.mjs`.

## 5. Transport security and network

* Backend served over TLS (uvicorn, TLS 1.3 negotiated in the test) with a certificate from a project CA
  (`deploy/make_certs.sh`). HSTS header on HTTPS responses.
* Computer 2's proxy verifies the certificate against the CA (`secure: true` + `NODE_EXTRA_CA_CERTS`).
  An untrusted certificate fails closed.
* ufw on Computer 1: only TCP 8443 from Computer 2. MySQL listens on 127.0.0.1 and the app uses the Unix socket.
* Responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`. API documentation pages (`/docs`) are disabled.

## 6. Database security

* Three MySQL accounts with least privilege (`docs/MYSQL_SETUP.md`). The application account cannot
  create, alter or drop tables, and cannot update or delete audit rows.
* All SQL goes through SQLAlchemy with bound parameters (`test_sql_injection_strings_are_inert`).
* Foreign keys, unique constraints (`users.username`, `employees.employee_number`,
  `employees.national_id_hash`, `departments.code`, `payment_runs.idempotency_key`,
  `payroll_records(run_id, employee_id)`).
* Payroll calculation is one transaction: either the run and all its records are saved, or nothing
  (`test_failure_mid_calculation_rolls_back_everything`, `test_payroll_rollback_leaves_no_partial_records`).

## 7. Audit log

Recorded: login success/failure (with attempted username and IP), rate
limiting, token refresh/reuse, logout, key registration/revocation, user creation/update/password
reset, permission changes, department changes, employee creation/update, **viewing decrypted
personal data**, contracts, salary changes, allowances/bonuses/overtime/deductions (create and delete),
payroll run create/approve/process/cancel, every denied access, every invalid or replayed signature.

Audit rows contain field **names** and ids, never passwords, tokens, personal data or amounts
(`test_audit_details_contain_no_amounts`, `test_admin_can_read_audit_log_but_sees_no_salary_values`).

Append-only, in three layers:
1. The ORM refuses UPDATE/DELETE on `AuditLog` (`test_audit_log_is_append_only_in_orm`);
2. The MySQL account `hr_app` has only SELECT/INSERT on `audit_log`;
3. MySQL triggers reject any UPDATE/DELETE on `audit_log`, even by the MySQL administrator using normal SQL.

There is no API endpoint to change or delete audit rows. A MySQL administrator could still drop the
triggers. Protecting against a malicious DBA would need external log shipping, which is not implemented.

## 8. Known limitations (honest list)

* Login rate limiting is in memory: it resets on restart and is per backend process (one process is used).
* Signing keys and tokens live in browser memory: reloading the page signs out. An XSS bug in the
  frontend could still *use* the session (but not export the private key). React escapes all output.
* No key-rotation tool for `FIELD_MASTER_KEY`; no HSM; the server RSA key is an unencrypted PEM file
  protected by file permissions (600).
* The project CA is self-made (fine for a LAN demo; a public deployment would use a real CA).
