# Password reset: RSA-OAEP delivery + Argon2id storage

## Where each technique is used (and why)

| Job | Technique | Why this one |
|---|---|---|
| Store passwords, check them at login | **Argon2id** (`argon2-cffi`, `app/security.py`) | Passwords must never be recoverable. A hash is one-way, salted and deliberately slow, so a stolen database does not reveal them. Nothing ever decrypts a stored password. |
| Hand a temporary password from the admin to the user | **RSA-OAEP, SHA-256, 2048-bit** (`cryptography` on the server, WebCrypto in the browser) | The password has to travel from one person to another and be read once. Only public-key encryption lets the server and the admin produce a message that only the user's browser can read. |
| Sign requests and responses (already in place) | RSA PKCS#1 v1.5 signatures | Integrity and origin, see [SECURITY.md §4](SECURITY.md). This key is separate from the OAEP keys. |

RSA does **not** replace hashing. The login never looks at the RSA ciphertext. It verifies the submitted
password against the Argon2id hash in `users.password_hash`, the same as before.

## The workflow

```
 user's browser                         server                               admin
 ──────────────                         ──────                               ─────
 1. generate RSA-OAEP key pair
    (private key: non-extractable,
     kept in IndexedDB)
 2. POST /auth/password-reset ───────▶  store username + PUBLIC key
    {username, public_key_pem}          + SHA-256 fingerprint
    ◀── {request_id, key_fingerprint}   (status PENDING)
 3. user reads the fingerprint ─────────────── phone / in person ──────────▶ 4. compares it with the one
                                                                               shown in Admin → Users
                                        5. POST /password-reset-requests/{id}/approve
                                           {password, fingerprint_verified: true}
                                           • policy check (8+, upper, lower, digit)
                                           • users.password_hash = Argon2id(password)
                                           • users.must_change_password = true
                                           • sessions + signing keys revoked
                                           • encrypted_password = RSA-OAEP(public key, password)
                                           • the plaintext is discarded with the request
 6. POST /auth/password-reset/status ─▶ returns the ciphertext ONCE,
    {request_id}                        then wipes it (status COLLECTED)
 7. decrypt with the private key,
    show the temporary password
 8. log in → must_change_password ───▶  every permission-checked route answers
                                        403 "Password change required"
 9. POST /auth/change-password ──────▶  verify the current password against Argon2id,
    (signed request)                    store Argon2id(new), clear the flag
```

What the fingerprint check is for: anyone can submit a forgot-password request for anyone's username,
with a key they control. If the admin approved it without checking, the attacker would receive the
temporary password. So the admin assigns a password only after the user reads out the same fingerprint
that the admin sees. The API refuses an approval unless `fingerprint_verified` is true. Approving is
still the admin's judgment call, and the audit log records the fingerprint of the key they approved.

Other properties:

* **No plaintext at rest or in logs.** The `password_reset_requests` row holds only RSA ciphertext,
  which the server cannot decrypt because it never has the private key. The ciphertext is deleted once
  collected. Audit rows hold ids and the key fingerprint, never the password. Tests check all of this
  (`test_full_reset_flow`).
* **No account enumeration.** An unknown username gets a response of the same shape, and its
  `request_id` always reports `PENDING`.
* **Rate limited.** The reset endpoints share the login limit (per IP, `LOGIN_RATE_LIMIT_PER_MIN`).
* **Admin direct reset** (*Reset password* button, `tools.reset_password`) also sets
  `must_change_password`. In that case the admin passes the password on in person, without RSA.

## RSA key lifecycle

| Key | Created | Stored | Used | Destroyed |
|---|---|---|---|---|
| Requester's OAEP private key | In the user's browser when they click *Request a password reset* (`crypto.subtle.generateKey`, RSA-OAEP, 2048-bit, e = 65537, SHA-256) | IndexedDB of that browser profile, as a **non-extractable** `CryptoKey`: page scripts can use it to decrypt but cannot read the key bytes. It never leaves the device. | Once, to decrypt the temporary password | Removed from IndexedDB after a successful decrypt, or when the user clicks *Start over* |
| Requester's OAEP public key | Same moment | `password_reset_requests.public_key_pem`. The server rejects keys under 2048 bits and anything that is not RSA. | Server-side encryption at approval | Stays with the request row as history (public, not secret) |
| Server signing key (existing) | First start, `app/crypto.py` (RSA-3072) | `SERVER_PRIVATE_KEY_PATH` (default `backend/server_rsa_private.pem`), file mode 600 | Response signatures only, never OAEP | Delete the file and restart to rotate (clients that pin the fingerprint must be updated) |

The server needs no new private key for this feature, because decryption only happens on the receiving
side. Nothing is hardcoded:

* `.gitignore` excludes `*.pem`, `*.key` and `.env`. Check with `git ls-files | grep -E 'pem|key'`;
  it should list nothing.
* To keep the server key outside the source tree, point the setting elsewhere, for example
  `SERVER_PRIVATE_KEY_PATH=/etc/hr-payroll/server_rsa_private.pem`, owned by the service user with mode 600.

If you need to generate an RSA key by hand (for example for a scripted client like `tools/signed_client.py`):

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out client_private.pem
chmod 600 client_private.pem
openssl pkey -in client_private.pem -pubout -out client_public.pem   # this is what you send
```

## Configuration

No new settings. The feature uses the existing ones:

| Setting | Effect |
|---|---|
| `LOGIN_RATE_LIMIT_PER_MIN` | also limits `/auth/password-reset` and `/auth/password-reset/status` per IP |
| `SERVER_PRIVATE_KEY_PATH` | location of the server signing key (see above) |

Database: run `venv/bin/alembic upgrade head` (migration `0012`). On MySQL, also re-apply
`deploy/mysql_02_grants.sql` (`sudo mysql < deploy/mysql_02_grants.sql`). It grants `hr_app`
SELECT/INSERT/UPDATE on the new `password_reset_requests` table.

## Tests

`backend/tests/test_password_reset.py`:

| Test | Shows |
|---|---|
| `test_rsa_oaep_roundtrip_with_private_key` | public-key encrypt → private-key decrypt, 256-byte ciphertext (2048-bit key), randomised output |
| `test_rsa_oaep_wrong_private_key_cannot_decrypt` | another private key fails |
| `test_rsa_keys_below_2048_bits_rejected` | 1024-bit keys refused |
| `test_argon2id_hash_and_verify` | `$argon2id$` hashes, salted, verify true/false |
| `test_password_policy` | 8+ chars with upper, lower and digit |
| `test_full_reset_flow` | the whole workflow above, including no plaintext in the DB or audit log, one-time collection, forced change, old/temporary passwords stop working |
| `test_only_admin_can_review_requests` | HR → 403, Finance → 403, unsigned → 401 |
| `test_reject_and_no_double_decision` | rejection, no approve-after-reject, old password still works |
| `test_unknown_user_is_indistinguishable` | no username enumeration |
| `test_reset_request_rejects_weak_or_bogus_keys` | key validation |
| `test_admin_direct_reset_also_forces_change` | the existing admin reset now forces a change too |

Run them from `backend/`: `venv/bin/python -m pytest -q tests/test_password_reset.py`
