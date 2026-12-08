"""Reference client: performs password login, registers an RSA key, signs every request and
verifies every response. Mirrors what the browser (WebCrypto) client must do."""
import base64
import json
import time
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
import hashlib


class SignatureError(Exception):
    pass


class SignedClient:
    def __init__(self, http, prefix="/api/v1", clock=time.time):
        self.http, self.prefix, self.clock = http, prefix, clock
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.key_id = self.access = self.refresh = None
        self.user_id = None
        self.verify_responses = True
        self.server_pub = serialization.load_pem_public_key(
            http.get(f"{prefix}/auth/server-key").json()["public_key_pem"].encode())

    def public_pem(self):
        return self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    # ---- login ----
    def login(self, username, password):
        r = self.http.post(f"{self.prefix}/auth/login", json={"username": username, "password": password})
        return r

    # The TOTP secret of each account, kept per HTTP client so a test can sign in again later, plus the last
    # step each account used (the server refuses a code twice, so a quick second sign-in uses the next step).
    def _mfa_state(self):
        if not hasattr(self.http, "_totp"):
            self.http._totp = {}
        return self.http._totp

    def totp_code(self, username):
        from app import mfa
        secret, last = self._mfa_state()[username]
        now = int(self.clock()) // mfa.PERIOD
        step = max(now, last + 1)
        if step > now + mfa.DRIFT:
            raise RuntimeError("no unused TOTP step left in the drift window; advance the clock")
        self._mfa_state()[username] = (secret, step)
        return mfa.hotp(secret, step)

    def full_login(self, username, password):
        """Password + TOTP second factor (enrolling on first use), then registers this client's RSA signing key.
        Returns the final (token-issuing) response."""
        r = self.login(username, password)
        assert r.status_code == 200, r.text
        token = r.json()["mfa_token"]
        if not r.json()["mfa_enrolled"]:
            s = self.http.post(f"{self.prefix}/auth/mfa/setup", json={"mfa_token": token})
            assert s.status_code == 200, s.text
            self._mfa_state()[username] = (s.json()["secret"], 0)
        r = self.http.post(f"{self.prefix}/auth/mfa/verify",
                           json={"mfa_token": token, "code": self.totp_code(username)})
        assert r.status_code == 200, r.text
        d = r.json()
        self.recovery_codes = d.get("recovery_codes") or getattr(self, "recovery_codes", None)
        self.access, self.refresh = d["access_token"], d["refresh_token"]
        self.register_key()
        return r

    def register_key(self):
        r = self.http.post(f"{self.prefix}/auth/keys", json={"public_key_pem": self.public_pem(),
                           "device_label": "reference-client"},
                           headers={"Authorization": f"Bearer {self.access}"})
        self.key_id = r.json()["key_id"]
        import jwt
        self.user_id = int(jwt.decode(self.access, options={"verify_signature": False})["sub"])

    # ---- signed requests ----
    def build_headers(self, method, path, body: bytes, ts=None, nonce=None):
        ts = str(int(self.clock() if ts is None else ts))
        nonce = nonce or uuid.uuid4().hex
        msg = "\n".join([method, path, ts, nonce, hashlib.sha256(body).hexdigest(), str(self.user_id)]).encode()
        sig = base64.b64encode(self.key.sign(msg, padding.PKCS1v15(), hashes.SHA256())).decode()
        return {"Authorization": f"Bearer {self.access}", "X-Key-Id": self.key_id, "X-Timestamp": ts,
                "X-Nonce": nonce, "X-Signature": sig, "Content-Type": "application/json"}, nonce

    def request(self, method, path, json_body=None, **kw):
        body = json.dumps(json_body, separators=(",", ":")).encode() if json_body is not None else b""
        headers, nonce = self.build_headers(method, self.prefix + path, body, **kw)
        r = self.http.request(method, self.prefix + path, content=body, headers=headers)
        if self.verify_responses:
            self.check_response(r, nonce)
        return r

    def check_response(self, r, nonce):
        sig = r.headers.get("x-server-signature")
        msg = f"{r.status_code}\n{hashlib.sha256(r.content).hexdigest()}\n{nonce}".encode()
        try:
            self.server_pub.verify(base64.b64decode(sig or ""), msg, padding.PKCS1v15(), hashes.SHA256())
        except (InvalidSignature, ValueError):
            raise SignatureError("server response signature invalid")

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body, **kw)

    def patch(self, path, body=None, **kw):
        return self.request("PATCH", path, body, **kw)

    def put(self, path, body=None, **kw):
        return self.request("PUT", path, body, **kw)
