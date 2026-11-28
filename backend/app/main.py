import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text

from .config import settings
from .crypto import server_private_key, sha256_hex, sign
from .db import engine
from .routers import admin, attendance, auth, budgets, finance, hr, leave, lifecycle, payments, payslips, reports, selfservice, workflow

log = logging.getLogger("hr")


def _check_master_key():
    """Decrypt one existing ciphertext. A wrong FIELD_MASTER_KEY would otherwise only show up later as
    errors on every encrypted record; losing the key means the encrypted data cannot be recovered."""
    from .crypto import decrypt
    with engine.connect() as c:
        for table, col, purpose in (("employees", "national_id", "employees.national_id"),):
            blob = c.execute(text(f"select {col} from {table} where {col} is not null limit 1")).scalar()
            if blob is not None:
                try:
                    decrypt(blob, purpose)
                except Exception:
                    raise RuntimeError("FIELD_MASTER_KEY does not match the data in the database "
                                       "(restore the original key from your backup; see docs/SECURITY.md)") from None
                return


@asynccontextmanager
async def lifespan(_app):
    # The schema is owned by Alembic migrations (`alembic upgrade head`), not created here:
    # in production the application's database account has no CREATE/ALTER privilege.
    tables = set(inspect(engine).get_table_names())
    if "alembic_version" not in tables or "users" not in tables:
        raise RuntimeError("Database schema missing: run `alembic upgrade head` first (see docs/BACKEND_SETUP.md)")
    _check_master_key()
    server_private_key()  # load (or create on first start) the RSA signing key before serving
    log.warning("HR backend ready: database=%s signatures_required=%s",
                engine.url.render_as_string(hide_password=True), settings.signature_required)
    yield


app = FastAPI(title="University HR & Payroll (secure)", docs_url=None, redoc_url=None, lifespan=lifespan)

if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "X-Key-Id", "X-Timestamp",
                                      "X-Nonce", "X-Signature"],
                       expose_headers=["X-Server-Signature"])


@app.middleware("http")
async def sign_responses(request: Request, call_next):
    """Every /api/v1 response is signed by the server's RSA key over (status, sha256(body), request nonce),
    so the client can detect tampering and replayed responses."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/v1"):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    nonce = request.headers.get("x-nonce", "")
    msg = f"{resp.status_code}\n{sha256_hex(body)}\n{nonce}".encode()
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    headers["X-Server-Signature"] = sign(msg)
    headers["Cache-Control"] = "no-store"
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "no-referrer"
    if request.url.scheme == "https":
        headers["Strict-Transport-Security"] = "max-age=31536000"
    return Response(content=body, status_code=resp.status_code, headers=headers)


@app.get("/api/v1/health")
def health():
    """Public liveness check used by the deployment tests. Reveals no data."""
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
        return {"status": "ok", "database": "ok"}
    except Exception:
        return Response('{"status":"degraded","database":"unreachable"}', status_code=503,
                        media_type="application/json")


ROUTERS = [auth.router, admin.router, hr.router, finance.router, payslips.router, workflow.router, attendance.router, leave.router, lifecycle.router, reports.router, payments.router, budgets.router, selfservice.router]
for r in ROUTERS:
    app.include_router(r, prefix="/api/v1")
