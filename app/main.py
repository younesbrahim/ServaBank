"""FastAPI application. Imperative workflows are intentionally explicit for the coursework."""
from fastapi import FastAPI, HTTPException, Depends, Header, Request, Query
from contextlib import asynccontextmanager
from fastapi.responses import FileResponse, JSONResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import Field, EmailStr
from .schemas.requests import StrictRequestModel
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import secrets, hmac, hashlib, base64, json, time, uuid, os, struct, re, sqlite3, csv, io, smtplib
from email.message import EmailMessage
import logging
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from .database import init_db, connect, managed_connection, connection_scope, open_pool, close_pool, pool_stats, transaction, DB_BACKEND, date_expression, _integrity_error_type
from .logic import verifierMontant
from .services.ledger import post_ledger
from .services.transactions import TransactionService
from .services.approvals import ApprovalService
from .api.operations import build_operations_router
from .api.approvals import build_approvals_router
from .api.audit import build_audit_router
from .api.audit_integrity import build_audit_integrity_router
from .api.reports import build_reports_router
from .api.notifications import build_notifications_router
from .api.clients import build_clients_router
from .api.cash import build_cash_router
from .api.customer_service import build_customer_service_router
from .api.security_events import build_security_events_router
from .api.security_monitoring import build_security_monitoring_router
from .api.ledger_integrity import build_ledger_integrity_router
from .api.account_reconciliation import build_account_reconciliation_router
from .api.admin_operations import build_admin_operations_router
from .api.backup_monitor import build_backup_monitor_router
from .services.audit import AuditService
from .services.audit_chain import append_audit
from .services.ledger_integrity import LedgerIntegrityService
from .services.account_reconciliation import AccountReconciliationService
from .services.admin_operations import AdminOperationsService
from .services.backup_monitor import BackupMonitoringService
from .services.security_monitoring import SecurityMonitoringService
from .services.reporting import ReportingService
from .services.cash import CashService
from .services.notifications import NotificationService
from .services.clients import ClientService
from .repositories.accounts import lock_account, lock_accounts
from .repositories.transactions import lock_idempotency_key as repository_lock_idempotency_key
from .security.passwords import hash_password, verify_password, needs_rehash, DUMMY_PASSWORD_HASH
from .security.client_ip import client_ip
from .security.rate_limit import request_limiter, request_limit_policy
from .security.configuration import load_signing_secret
from .security.log_safety import safe_log_text, subject_fingerprint
from .security.runtime_policy import validate_runtime_security
from .build_info import VERSION
from .services.request_metrics import request_metrics
from .services.schema_readiness import inspect_schema_readiness
from .api.performance import build_performance_router
from .api.digital_banking import build_digital_banking_router, check_customer_transfer_limit, record_transfer_risk
from .api.advantage import build_advantage_router
from .api.advantage_reconciliation import build_advantage_reconciliation_router
from .api.advantage_collections import build_advantage_collections_router
from .api.payment_provider_webhooks import build_payment_provider_webhook_router
from .api.currencies import build_currency_router

logger = logging.getLogger("bankservices.auth")
BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parent / ".env")
SECRET = load_signing_secret(os.getenv("BANKSERVICES_SECRET"))
@asynccontextmanager
async def lifespan(_app):
    validate_runtime_security()
    open_pool()
    try:
        init_db()
        scrub_legacy_login_identifiers()
        # Keep startup limited to schema migrations and first-admin bootstrap.
        # Demo identities and financial records are added only by the explicit
        # run_demo_data.bat maintenance action, never during normal startup.
        seed()
        yield
    finally:
        close_pool()

app = FastAPI(title="SEREVA Bank API", version=VERSION, description="Layered banking management API with paginated and exportable transaction history, versioned migrations, PostgreSQL pooling, role-specific portals, safer Windows first-run configuration, double-entry ledger, customer email PIN authentication and safe simulated cards", lifespan=lifespan)
_allowed_hosts_raw = os.getenv("BANK_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver,bankservices")
_allowed_hosts = [host.strip() for host in _allowed_hosts_raw.split(",") if host.strip()]
_require_https = os.getenv("BANK_REQUIRE_HTTPS", "false").strip().lower() in {"1", "true", "yes"}
if _require_https and (not _allowed_hosts or "*" in _allowed_hosts):
    raise RuntimeError("Cloud mode requires BANK_ALLOWED_HOSTS with explicit hostnames; wildcard hosts are forbidden.")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_allowed_hosts or ["localhost", "127.0.0.1", "testserver"])
REACT_DIST = BASE / "static" / "react"
# Keep API modules importable for tests and maintenance tasks before the SPA is built.
# Runtime launchers and the Docker image build React before exposing the application UI.
if (REACT_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=REACT_DIST / "assets"), name="react-assets")


TRANSFER_REQUIRES_MFA = os.getenv("BANK_REQUIRE_TRANSFER_MFA", "true").strip().lower() not in {"0", "false", "no"}
SESSION_IDLE_MINUTES = min(120, max(5, int(os.getenv("BANK_SESSION_IDLE_MINUTES", "30"))))

RATE_LIMIT_ENABLED = os.getenv("BANK_RATE_LIMIT_ENABLED", "true").strip().lower() not in {"0", "false", "no"}
MAX_REQUEST_BYTES = max(16_384, min(2_097_152, int(os.getenv("BANK_MAX_REQUEST_BYTES", "1048576"))))


@app.middleware("http")
async def release_request_database_connections(request: Request, call_next):
    """Apply bounded ingress guards, release DB connections and sample API latency."""
    started = time.perf_counter()
    status_code = 500

    def apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        csp = ("default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
               "form-action 'self'; script-src 'self'; "
               "style-src 'self' 'unsafe-inline'; "
               "img-src 'self' data: blob: https:; font-src 'self' data:; "
               "connect-src 'self'; manifest-src 'self'")
        if _require_https:
            csp += "; upgrade-insecure-requests"
        response.headers.setdefault("Content-Security-Policy", csp)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if os.getenv("BANK_REQUIRE_HTTPS", "false").strip().lower() in {"1", "true", "yes"}:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    try:
        # This backend does not expose an upload API; reject unexpectedly large
        # request bodies before they consume a database connection or CPU.
        raw_length = request.headers.get("content-length")
        if raw_length:
            try:
                content_length = int(raw_length)
            except ValueError:
                status_code = 400
                return apply_security_headers(JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header"}))
            if content_length < 0 or content_length > MAX_REQUEST_BYTES:
                status_code = 413
                return apply_security_headers(JSONResponse(status_code=413, content={"detail": "Request body is too large"}))

        if RATE_LIMIT_ENABLED:
            policy = request_limit_policy(request.method, request.url.path)
            if policy:
                scope, limit, window_seconds = policy
                decision = request_limiter.check(
                    f"{scope}:{client_ip(request)}", limit=limit, window_seconds=window_seconds
                )
                if not decision.allowed:
                    status_code = 429
                    limited = JSONResponse(
                        status_code=429,
                        content={"detail": "Too many requests. Please wait before trying again."},
                        headers={"Retry-After": str(decision.retry_after),
                                 "RateLimit-Limit": str(decision.limit),
                                 "RateLimit-Remaining": "0"},
                    )
                    return apply_security_headers(limited)

        with connection_scope():
            response = await call_next(request)
        status_code = response.status_code
        return apply_security_headers(response)
    finally:
        # Route templates avoid retaining customer/account IDs from concrete URLs.
        if request.url.path.startswith("/api/"):
            route = request.scope.get("route")
            route_template = getattr(route, "path", "unmatched")
            request_metrics.record(
                method=request.method,
                route=route_template,
                status_code=status_code,
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )

class LoginIn(StrictRequestModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, min_length=6, max_length=32)
    portal: str | None = Field(default=None, pattern=r"^(admin|employee|client|staff|customer)$")
class EmailOtpRequestIn(StrictRequestModel):
    email: str = Field(min_length=5, max_length=150, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    language: str = Field(default="fr", pattern=r"^(fr|en|ar)$")

class EmailOtpVerifyIn(StrictRequestModel):
    email: str = Field(min_length=5, max_length=150, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    code: str = Field(pattern=r"^[0-9]{6}$")
    totp_code: str | None = Field(default=None, min_length=6, max_length=32)

class VirtualCardCreateIn(StrictRequestModel):
    account_id: int = Field(gt=0)
class CardRevealIn(StrictRequestModel):
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, min_length=6, max_length=32)

class MfaCodeIn(StrictRequestModel):
    code: str = Field(min_length=6, max_length=32)
class MfaDisableIn(StrictRequestModel):
    password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=6, max_length=32)
class PasswordChangeIn(StrictRequestModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
class StaffUserIn(StrictRequestModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=128)
    role: str = Field(pattern=r"^(ADMIN|MANAGER|TELLER)$")
    branch_id: int | None = None
class BranchIn(StrictRequestModel):
    code: str = Field(min_length=2, max_length=12, pattern=r"^[A-Z0-9_-]+$")
    name: str = Field(min_length=2, max_length=100)
    address: str = Field(default='', max_length=200)
class ClientIn(StrictRequestModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=5, max_length=150)
    phone: str = Field(min_length=5, max_length=30)
class CustomerAccessIn(StrictRequestModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=128)
class CustomerProfileUpdateIn(StrictRequestModel):
    email: str = Field(min_length=5, max_length=150)
    phone: str = Field(min_length=5, max_length=30)
class CustomerTransferIn(StrictRequestModel):
    source_account_id: int = Field(gt=0)
    destination_account_number: str = Field(min_length=5, max_length=40)
    amount: str = Field(min_length=1, max_length=24)
    description: str = Field(default='', max_length=200)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=80)
    totp_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
class AccountIn(StrictRequestModel):
    client_id: int = Field(gt=0)
    account_type: str = Field(pattern=r"^(COURANT|EPARGNE)$")
    currency: str = Field(default="DZD", pattern=r"^[A-Z]{3}$")


def _mfa_fernet():
    key = base64.urlsafe_b64encode(hashlib.sha256(SECRET + b":bankservices-mfa-encryption").digest())
    return Fernet(key)

def _encrypt_mfa_secret(secret: str) -> str:
    return _mfa_fernet().encrypt(secret.encode()).decode()

def _decrypt_mfa_secret(encrypted: str) -> str:
    return _mfa_fernet().decrypt(encrypted.encode()).decode()

def _card_fernet():
    """Context-derived local key; production must use managed key storage."""
    if len(SECRET) < 32 or SECRET == b"CHANGE_THIS_DEMO_SECRET_BEFORE_DEPLOYMENT":
        raise RuntimeError("Set a unique BANKSERVICES_SECRET before storing virtual-card PANs")
    key = base64.urlsafe_b64encode(hashlib.sha256(SECRET + b":sereva-virtual-pan-encryption-v1").digest())
    return Fernet(key)

def _encrypt_card_pan(pan: str) -> str:
    return _card_fernet().encrypt(pan.encode()).decode()

def _decrypt_card_pan(ciphertext: str) -> str:
    return _card_fernet().decrypt(ciphertext.encode()).decode()

def _totp(secret: str, at: float | None = None) -> str:
    counter = int((time.time() if at is None else at) // 30)
    key = base64.b32decode(secret.upper() + "=" * ((8 - len(secret) % 8) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0f
    number = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1_000_000
    return f"{number:06d}"

def _matching_totp_step(secret: str, code: str | None) -> int | None:
    if not code or not re.fullmatch(r"\d{6}", code.strip()):
        return None
    try:
        current = int(time.time() // 30)
        for offset in (-1, 0, 1):
            step = current + offset
            if hmac.compare_digest(_totp(secret, step * 30), code.strip()):
                return step
    except Exception:
        return None
    return None

def _verify_totp(secret: str, code: str | None) -> bool:
    return _matching_totp_step(secret, code) is not None

def _consume_recovery_code(con, user_id: int, code: str) -> bool:
    digest = hashlib.sha256(code.strip().upper().encode()).hexdigest()
    row = con.execute("SELECT id FROM mfa_recovery_codes WHERE user_id=? AND code_hash=? AND used_at IS NULL", (user_id, digest)).fetchone()
    if not row:
        return False
    changed = con.execute("UPDATE mfa_recovery_codes SET used_at=CURRENT_TIMESTAMP WHERE id=? AND used_at IS NULL", (row["id"],))
    # A recovery code is single-use even under concurrent login attempts.
    return changed.rowcount == 1

def _verify_mfa_code(con, user, code: str | None) -> bool:
    if not user["mfa_enabled"]:
        return True
    try:
        step = _matching_totp_step(_decrypt_mfa_secret(user["mfa_secret"]), code)
        if step is not None and step > int(user["mfa_last_step"] or 0):
            changed = con.execute("UPDATE users SET mfa_last_step=? WHERE id=? AND mfa_last_step<?", (step, user["id"], step))
            if changed.rowcount:
                return True
    except (InvalidToken, TypeError, ValueError):
        pass
    return bool(code and _consume_recovery_code(con, user["id"], code))


def _consume_step_up_totp(con, user_id: int, code: str | None) -> None:
    """Require a fresh six-digit TOTP for a sensitive customer action.

    Recovery codes are intentionally not accepted for transfer confirmation.
    The caller must run this inside the same transaction as the protected action,
    so a failed action does not consume a valid time step.
    """
    row = con.execute(
        "SELECT mfa_enabled,mfa_secret,mfa_last_step FROM users WHERE id=?",
        (user_id,),
    ).fetchone()
    if not row or not row["mfa_enabled"] or not row["mfa_secret"]:
        raise HTTPException(403, "Enable authenticator-based MFA before requesting a transfer.")
    try:
        step = _matching_totp_step(_decrypt_mfa_secret(row["mfa_secret"]), code)
    except (InvalidToken, TypeError, ValueError):
        step = None
    if step is None:
        raise HTTPException(401, "A valid six-digit authenticator code is required.")
    if step <= int(row["mfa_last_step"] or 0):
        raise HTTPException(409, "This authenticator code has already been used. Wait for the next code.")
    changed = con.execute(
        "UPDATE users SET mfa_last_step=? WHERE id=? AND mfa_enabled=1 AND mfa_last_step<?",
        (step, user_id, step),
    )
    if changed.rowcount != 1:
        raise HTTPException(409, "This authenticator code has already been used. Wait for the next code.")

def scrub_legacy_login_identifiers() -> int:
    """Migrate plaintext throttle keys to versioned HMAC IDs without losing locks.

    Legacy case/whitespace variants can collapse to the same keyed fingerprint.
    Merge those rows before rewriting because (username_key, client_ip) is unique.
    """
    from collections import defaultdict

    groups = defaultdict(list)
    with transaction() as con:
        rows = con.execute(
            "SELECT username_key,client_ip,failed_count,locked_until,updated_at FROM login_attempts"
        ).fetchall()
        for row in rows:
            value = str(row["username_key"] or "")
            if re.fullmatch(r"h1_[0-9a-f]{20}", value):
                continue
            fingerprint = subject_fingerprint(value, SECRET)
            groups[(fingerprint, str(row["client_ip"] or ""))].append(row)

        updated = 0
        for (fingerprint, ip), legacy_rows in groups.items():
            # Preserve an active lock and accumulate failures, bounded to avoid overflow.
            failed_count = min(1_000_000, sum(max(0, int(row["failed_count"] or 0)) for row in legacy_rows))
            locked_until = max(float(row["locked_until"] or 0) for row in legacy_rows)
            updated_at = max(str(row["updated_at"] or "") for row in legacy_rows)
            for row in legacy_rows:
                con.execute(
                    "DELETE FROM login_attempts WHERE username_key=? AND client_ip=?",
                    (row["username_key"], row["client_ip"]),
                )
            con.execute(
                "INSERT INTO login_attempts(username_key,client_ip,failed_count,locked_until,updated_at) VALUES(?,?,?,?,?)",
                (fingerprint, ip, failed_count, locked_until, updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
            )
            updated += len(legacy_rows)
    return updated


def issue_token(user: dict, request: Request | None = None) -> str:
    now = int(time.time())
    token_id = secrets.token_urlsafe(24)
    expires = now + 8 * 3600
    payload = base64.urlsafe_b64encode(json.dumps({"uid": user["id"], "role": user["role"], "exp": expires, "jti": token_id}).encode()).decode().rstrip("=")
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    client_ip_value = client_ip(request) if request is not None else "unknown"
    user_agent = safe_log_text(request.headers.get("user-agent", ""), 250) if request else ""
    with transaction() as con:
        con.execute("INSERT INTO auth_sessions(user_id,token_id,client_ip,user_agent,expires_at) VALUES(?,?,?,?,?)",
                    (user["id"], token_id, client_ip_value, user_agent, expires))
    return payload + "." + sig

def current_user(authorization: str | None = Header(default=None)):
    """Authenticate a bearer token without disguising database outages as bad credentials."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentification requise")
    token = authorization[7:].strip()
    if not token or len(token) > 4096:
        raise HTTPException(401, "Session invalide ou expirée")

    # Token parsing and signature validation are deliberately isolated from DB access:
    # malformed/expired tokens are 401, while an unavailable DB is a 503.
    try:
        payload, sig = token.split(".", 1)
        expected = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise ValueError("invalid signature")
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        user_id = int(data["uid"])
        token_id = data["jti"]
        expires_at = float(data["exp"])
        if user_id <= 0 or not isinstance(token_id, str) or not token_id or expires_at <= time.time():
            raise ValueError("invalid token claims")
    except Exception as exc:
        raise HTTPException(401, "Session invalide ou expirée") from exc

    try:
        with managed_connection() as con:
            row = con.execute(
                "SELECT id,username,role,client_id,active,branch_id FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
            session = con.execute(
                "SELECT id,last_seen_at FROM auth_sessions WHERE token_id=? AND user_id=? AND revoked_at IS NULL AND expires_at>?",
                (token_id, user_id, time.time()),
            ).fetchone()
            if session:
                idle_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=SESSION_IDLE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
                if str(session["last_seen_at"] or "") < idle_cutoff:
                    con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND revoked_at IS NULL", (session["id"],))
                    session = None
                else:
                    last_seen_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
                    con.execute(
                        "UPDATE auth_sessions SET last_seen_at=CURRENT_TIMESTAMP WHERE id=? AND last_seen_at<?",
                        (session["id"], last_seen_cutoff),
                    )
    except Exception as exc:
        # Returning 401 here used to mislead users into resetting passwords when the
        # actual failure was PostgreSQL connectivity or a pool timeout.
        raise HTTPException(503, "Service d'authentification temporairement indisponible") from exc

    if not row or not row["active"] or not session:
        raise HTTPException(401, "Session invalide ou expirée")
    result = dict(row)
    result["session_id"] = session["id"]
    result["token_id"] = token_id
    return result

def require_roles(*roles):
    def dependency(user=Depends(current_user)):
        if user["role"] not in roles: raise HTTPException(403, "Permission insuffisante")
        return user
    return dependency

def assert_branch_access(user, account):
    if user['role'] not in ('ADMIN','CUSTOMER') and account['branch_id'] != user.get('branch_id'):
        raise HTTPException(403, "Accès interdit: compte appartenant à une autre agence")

def assert_client_branch_access(user, client):
    if user['role'] not in ('ADMIN','CUSTOMER') and client['branch_id'] != user.get('branch_id'):
        raise HTTPException(403, "Accès interdit: client appartenant à une autre agence")

def branch_filter(user, alias='a'):
    """Return a safe SQL fragment and args for staff branch isolation."""
    if user['role'] in ('ADMIN','CUSTOMER'):
        return '', []
    return f" AND {alias}.branch_id=?", [user.get('branch_id')]


def account_rows_for_update(con, account_ids):
    """Compatibility wrapper; account locking lives in the repository layer."""
    return lock_accounts(con, account_ids)

def account_for_update(con, account_id):
    """Compatibility wrapper; account locking lives in the repository layer."""
    return lock_account(con, account_id)

def lock_idempotency_key(con, key: str):
    """Compatibility wrapper for the transaction repository's key lock."""
    return repository_lock_idempotency_key(con, key)

def money_to_cents(value: str) -> int:
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(400, "Montant invalide")
    if not amount.is_finite() or not verifierMontant(amount):
        raise HTTPException(400, "Le montant doit être positif, fini et comporter au maximum deux décimales")
    return int(amount * 100)

def audit(con, user_id, action, entity_type, entity_id, details=""):
    return append_audit(con, user_id, action, entity_type, entity_id, details)

notification_service = NotificationService()


def notify_user(con, user_id, category, title, message, entity_type="", entity_id=None):
    """Compatibility adapter for services that write notifications in their transaction."""
    return notification_service.create(con, user_id, category, title, message, entity_type, entity_id)


def notify_client_users(con, client_id, category, title, message, entity_type="", entity_id=None):
    return notification_service.create_for_client(
        con, client_id, category, title, message, entity_type, entity_id
    )


def notify_staff_roles(con, roles, category, title, message, branch_id=None, entity_type="", entity_id=None):
    return notification_service.create_for_staff_roles(
        con, roles, category, title, message, branch_id, entity_type, entity_id
    )

# Large internal transfers require a second-person review (amount is in cents).
APPROVAL_THRESHOLD_CENTS = int(os.getenv("BANK_APPROVAL_THRESHOLD_CENTS", "10000000"))  # 100,000 DZD
transaction_service = TransactionService(
    audit=audit,
    notify_client_users=notify_client_users,
    notify_staff_roles=notify_staff_roles,
    notify_user=notify_user,
    approval_threshold_cents=APPROVAL_THRESHOLD_CENTS,
)

app.include_router(build_operations_router(transaction_service, require_roles))
approval_service = ApprovalService(
    audit=audit,
    notify_client_users=notify_client_users,
    notify_user=notify_user,
)
app.include_router(build_approvals_router(approval_service, require_roles))

audit_service = AuditService()
reporting_service = ReportingService()
app.include_router(build_audit_router(audit_service, require_roles))
app.include_router(build_audit_integrity_router(require_roles))
app.include_router(build_reports_router(reporting_service, require_roles))
app.include_router(build_notifications_router(notification_service, current_user))

client_service = ClientService(audit=audit, password_hasher=hash_password)
app.include_router(build_clients_router(client_service, require_roles, ClientIn, CustomerAccessIn))

cash_service = CashService()
app.include_router(build_cash_router(cash_service, current_user, require_roles))
app.include_router(build_customer_service_router(current_user, require_roles, audit, notify_staff_roles, notify_user))
app.include_router(build_security_events_router(require_roles))
app.include_router(build_security_monitoring_router(SecurityMonitoringService(), require_roles))
app.include_router(build_ledger_integrity_router(LedgerIntegrityService(), require_roles))
app.include_router(build_account_reconciliation_router(AccountReconciliationService(), require_roles))
app.include_router(build_admin_operations_router(AdminOperationsService(), require_roles))
backup_monitor_service = BackupMonitoringService()
app.include_router(build_backup_monitor_router(backup_monitor_service, require_roles))
app.include_router(build_performance_router(request_metrics, require_roles))
app.include_router(build_digital_banking_router(current_user, require_roles))
app.include_router(build_advantage_router(current_user, require_roles, audit, notify_user, notify_client_users, _consume_step_up_totp))
app.include_router(build_advantage_reconciliation_router(require_roles, audit))
app.include_router(build_advantage_collections_router(current_user, require_roles, audit, notify_client_users, _consume_step_up_totp))
app.include_router(build_payment_provider_webhook_router(require_roles))
app.include_router(build_currency_router(current_user, require_roles))

@app.get("/api/reports/financial")
def financial_report(period: str = Query("daily", pattern=r"^(daily|monthly)$"), on: str = Query(..., min_length=7, max_length=10), currency: str = Query("DZD", pattern=r"^[A-Z]{3}$"), user=Depends(require_roles("ADMIN", "MANAGER"))):
    try:
        return reporting_service.financial_report(user, period=period, on=on, currency=currency)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

@app.get("/api/reports/financial/export.csv")
def export_financial_report_csv(
    period: str = Query("daily", pattern=r"^(daily|monthly)$"),
    on: str = Query(..., min_length=7, max_length=10),
    currency: str = Query("DZD", pattern=r"^[A-Z]{3}$"),
    user=Depends(require_roles("ADMIN", "MANAGER")),
):
    """Export a scoped daily/monthly report, neutralizing spreadsheet formulas."""
    try:
        data = reporting_service.financial_report(user, period=period, on=on, currency=currency)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(["BANKSERVICES", "RAPPORT FINANCIER"])
    writer.writerow(["Période", "Journalier" if period == "daily" else "Mensuel"])
    writer.writerow(["Du", data["date_from"], "Au", data["date_to"]])
    writer.writerow([])
    writer.writerow(["Synthèse par type", "Nombre d’opérations", f"Montant ({currency})"])
    for kind, values in sorted(data["summary"].items()):
        writer.writerow([_csv_safe_cell(kind), int(values["count"]), f'{Decimal(str(values["amount"])).quantize(Decimal("0.01"))}'])

    writer.writerow([])
    writer.writerow(["Flux de trésorerie", f"Montant ({currency})"])
    for label, key in (("Dépôts", "deposits"), ("Retraits", "withdrawals"), ("Virements", "transfers")):
        writer.writerow([label, f'{Decimal(str(data["cash_flow"][key])).quantize(Decimal("0.01"))}'])

    writer.writerow([])
    writer.writerow(["Composantes financières", f"Montant ({currency})"])
    for label, key in (("Frais collectés", "fees"), ("Intérêts crédités", "interest_expense"), ("Contribution simplifiée", "fee_less_interest")):
        writer.writerow([label, f'{Decimal(str(data["profit_components"][key])).quantize(Decimal("0.01"))}'])
    writer.writerow([_csv_safe_cell(data["profit_note"])])

    writer.writerow([])
    writer.writerow(["Performance par agence", "Code", "Dépôts", "Retraits", "Frais", "Intérêts", "Opérations"])
    for row in data["by_branch"]:
        writer.writerow([_csv_safe_cell(row["name"]), _csv_safe_cell(row["code"]),
                         *[f'{Decimal(str(row[key])).quantize(Decimal("0.01"))}' for key in ("deposits", "withdrawals", "fees", "interest")],
                         int(row["operations"])])

    writer.writerow([])
    writer.writerow(["Activité par employé", "Dépôts", "Retraits", "Frais", "Intérêts", "Opérations"])
    for row in data["by_employee"]:
        writer.writerow([_csv_safe_cell(row["username"]),
                         *[f'{Decimal(str(row[key])).quantize(Decimal("0.01"))}' for key in ("deposits", "withdrawals", "fees", "interest")],
                         int(row["operations"])])

    filename = f'bankservices-financial-{period}-{data["date_from"]}-to-{data["date_to"]}.csv'
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@app.get("/api/reports/financial/export.xlsx")
def export_financial_report_xlsx(
    period: str = Query("daily", pattern=r"^(daily|monthly)$"),
    on: str = Query(..., min_length=7, max_length=10),
    currency: str = Query("DZD", pattern=r"^[A-Z]{3}$"),
    user=Depends(require_roles("ADMIN", "MANAGER")),
):
    """Export a branch-scoped financial report as a formula-safe XLSX workbook."""
    from .services.report_export import build_financial_xlsx
    try:
        data = reporting_service.financial_report(user, period=period, on=on, currency=currency)
        content = build_financial_xlsx(data, period=period)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    filename = f'bankservices-financial-{period}-{data["date_from"]}-to-{data["date_to"]}.xlsx'
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@app.get("/receipt.js", include_in_schema=False)
def receipt_print_script():
    """Serve the receipt print handler as a same-origin asset allowed by CSP."""
    script_path = BASE / "static" / "receipt.js"
    return FileResponse(
        script_path,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/transactions/{transaction_id}/receipt", response_class=HTMLResponse)
def transaction_receipt(transaction_id: int, user=Depends(current_user)):
    import html
    with managed_connection() as con:
        row = con.execute(
            "SELECT t.*,s.account_number source_number,d.account_number destination_number,sc.id source_client,dc.id destination_client,br.name branch_name,u.username operator "
            "FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id "
            "LEFT JOIN clients sc ON sc.id=s.client_id LEFT JOIN clients dc ON dc.id=d.client_id "
            "LEFT JOIN branches br ON br.id=COALESCE(s.branch_id,d.branch_id) LEFT JOIN users u ON u.id=t.created_by WHERE t.id=?",
            (transaction_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Opération introuvable")
    if user['role'] == 'CUSTOMER' and row['source_client'] != user.get('client_id') and row['destination_client'] != user.get('client_id'):
        raise HTTPException(404, "Opération introuvable")
    if user['role'] not in ('ADMIN','CUSTOMER') and row['source_account_id'] is not None:
        with managed_connection() as con:
            branch = con.execute("SELECT branch_id FROM accounts WHERE id=?", (row['source_account_id'],)).fetchone()
        if not branch or branch['branch_id'] != user.get('branch_id'):
            raise HTTPException(404, "Opération introuvable")
    def esc(v): return html.escape(str(v if v is not None else '—'))
    amount = int(row['amount_cents']) / 100
    content = f"""<!doctype html><html lang='fr'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Reçu {esc(row['reference'])}</title><style>body{{font:14px Arial,sans-serif;color:#172033;background:#f3f5f9;margin:0;padding:30px}}.receipt{{max-width:680px;margin:auto;background:#fff;padding:36px;border:1px solid #e3e8f0;border-radius:12px}}h1{{font-size:22px}}.muted{{color:#718096}}.line{{display:flex;justify-content:space-between;border-bottom:1px solid #edf0f4;padding:12px 0;gap:20px}}.amount{{font-size:25px;font-weight:bold}}button{{margin-top:22px;padding:12px 18px;background:#2862d5;color:white;border:0;border-radius:8px;cursor:pointer}}@media print{{body{{background:white;padding:0}}.receipt{{border:0}}button{{display:none}}}}</style></head><body><main class='receipt'><div class='muted'>SEREVA BANK · DIGITAL BANKING · REÇU D'OPÉRATION</div><h1>{esc(row['transaction_type'])}</h1><div class='line'><span>Référence</span><b>{esc(row['reference'])}</b></div><div class='line'><span>Date et heure</span><b>{esc(row['created_at'])}</b></div><div class='line'><span>Agence</span><b>{esc(row['branch_name'])}</b></div><div class='line'><span>Compte source</span><b>{esc(row['source_number'])}</b></div><div class='line'><span>Compte destination</span><b>{esc(row['destination_number'])}</b></div><div class='line'><span>Opérateur</span><b>{esc(row['operator'])}</b></div><div class='line'><span>Description</span><b>{esc(row['description'])}</b></div><div class='line'><span>Montant</span><b class='amount'>{amount:,.2f} {esc(row['currency'])}</b></div><div class='line'><span>Statut</span><b>{esc(row['status'])}</b></div><button id='print-receipt' type='button'>Imprimer le reçu</button><script src='/receipt.js' defer></script><p class='muted'>Document généré par SEREVA BANK. Référence vérifiable dans votre espace bancaire. Conservez ce reçu pour toute réclamation.</p></main></body></html>"""
    return HTMLResponse(content, headers={"Cache-Control":"no-store", "X-Content-Type-Options":"nosniff"})


def seed():
    con = connect()
    try:
        # Keep initial accounts, opening transactions and their ledger entries atomic.
        con.execute("BEGIN" if DB_BACKEND == "postgresql" else "BEGIN IMMEDIATE")
        if con.execute("SELECT COUNT(*) FROM users").fetchone()[0]: return
        branch_id=con.execute("SELECT id FROM branches WHERE code='HQ'").fetchone()['id']
        if DB_BACKEND == "postgresql":
            # Production-style PostgreSQL bootstrap: never create public demo credentials.
            username = os.getenv("BANK_BOOTSTRAP_ADMIN_USERNAME", "").strip()
            password = os.getenv("BANK_BOOTSTRAP_ADMIN_PASSWORD", "")
            if not username or len(password) < 16 or password.lower().startswith("replace"):
                raise RuntimeError("PostgreSQL is empty. Set BANK_BOOTSTRAP_ADMIN_USERNAME and a unique BANK_BOOTSTRAP_ADMIN_PASSWORD (16+ chars) in .env before startup.")
            con.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?, 'ADMIN', ?)", (username, hash_password(password), branch_id))
            con.commit()
            return
        if os.getenv("BANK_ALLOW_DEMO_USERS", "false").strip().lower() != "true":
            username = os.getenv("BANK_BOOTSTRAP_ADMIN_USERNAME", "").strip()
            password = os.getenv("BANK_BOOTSTRAP_ADMIN_PASSWORD", "")
            if not username or len(password) < 16 or password.lower().startswith("replace"):
                raise RuntimeError(
                    "SQLite is empty. Run scripts/setup_windows_env.py --mode local to generate a unique "
                    "first ADMIN password, or explicitly set BANK_ALLOW_DEMO_USERS=true for disposable demos."
                )
            con.execute(
                "INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,'ADMIN',?)",
                (username, hash_password(password), branch_id),
            )
            con.commit()
            return
        # Predictable demo identities are intentionally available only by explicit opt-in.
        con.execute("INSERT INTO clients(customer_number,first_name,last_name,email,phone,branch_id) VALUES('C-1001','Demo','Customer',?,'0550000001',?)",(os.getenv('BANK_DEMO_CUSTOMER_EMAIL','demo.customer@example.test'),branch_id))
        con.execute("INSERT INTO clients(customer_number,first_name,last_name,email,phone,branch_id) VALUES('C-1002','Sara','Benali','sara@example.test','0550000002',?)",(branch_id,))
        c1,c2 = [r[0] for r in con.execute("SELECT id FROM clients ORDER BY id").fetchall()]
        for username,role,client in [('admin','ADMIN',None),('manager','MANAGER',None),('teller','TELLER',None),('customer','CUSTOMER',c1)]:
            con.execute("INSERT INTO users(username,password_hash,role,client_id,branch_id) VALUES(?,?,?,?,?)", (username,hash_password('BankDemo2026!'),role,client,branch_id))
        con.execute("INSERT INTO accounts(account_number,client_id,account_type,balance_cents,branch_id) VALUES('DZ-CC-100001',?,'COURANT',25000000,?)",(c1,branch_id))
        con.execute("INSERT INTO accounts(account_number,client_id,account_type,balance_cents,branch_id) VALUES('DZ-EP-100002',?,'EPARGNE',12500000,?)",(c1,branch_id))
        con.execute("INSERT INTO accounts(account_number,client_id,account_type,balance_cents,branch_id) VALUES('DZ-CC-100003',?,'COURANT',8500000,?)",(c2,branch_id))
        # Opening balances are represented by balanced opening journal entries.
        for account in con.execute("SELECT id,balance_cents FROM accounts WHERE balance_cents > 0").fetchall():
            ref='OPEN-'+uuid.uuid4().hex[:10].upper()
            cur=con.execute("INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description) VALUES(?,?,?,?,?,?)",(ref,'OPENING',account['id'],account['balance_cents'],'COMPLETED','Solde initial de démonstration'))
            con.executemany("INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents) VALUES(?,?,?,?,?)",[(cur.lastrowid,None,'CASH_ASSET','DEBIT',account['balance_cents']),(cur.lastrowid,account['id'],'CUSTOMER_LIABILITY','CREDIT',account['balance_cents'])])
        con.commit()
    finally: con.close()

@app.get("/")
def home():
    index = REACT_DIST / "index.html"
    if not index.is_file():
        raise HTTPException(503, "React interface not built. Run the Windows launcher or build frontend/.")
    return FileResponse(index, headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})

@app.get("/api/health/live")
def health_live():
    return {"status": "UP", "service": "bankservices-api", "version": VERSION}

@app.get("/api/health/ready")
def health_ready():
    """Return ready only when the DB is reachable and its schema matches this build."""
    con = None
    try:
        con = connect()
        con.execute("SELECT 1").fetchone()
        schema = inspect_schema_readiness(con)
        if not schema["ready"]:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "NOT_READY",
                    "reason": schema["reason"],
                    "schema": schema,
                },
            )
        return {
            "status": "READY",
            "database": "PostgreSQL" if DB_BACKEND == "postgresql" else "SQLite",
            "schema": schema,
            "pool": pool_stats() if DB_BACKEND == "postgresql" else None,
        }
    except Exception as exc:
        logger.warning("Readiness database probe failed: %s", type(exc).__name__)
        raise HTTPException(503, "Base de données indisponible")
    finally:
        if con is not None:
            con.close()

@app.get("/api/admin/system/database-pool")
def admin_database_pool(user=Depends(require_roles("ADMIN"))):
    """Return safe PostgreSQL pool telemetry to administrators only."""
    return {
        "backend": "PostgreSQL" if DB_BACKEND == "postgresql" else "SQLite",
        "pool": pool_stats() if DB_BACKEND == "postgresql" else None,
        "note": "Counters are process-local diagnostics, not database-wide totals.",
    }


@app.get("/api/health")
def health():
    """Backward-compatible detailed health endpoint with migration readiness."""
    con = None
    try:
        con = connect()
        con.execute("SELECT 1").fetchone()
        schema = inspect_schema_readiness(con)
        if not schema["ready"]:
            return JSONResponse(
                status_code=503,
                content={"status": "NOT_READY", "reason": schema["reason"], "schema": schema},
            )
        result = {
            "status": "UP",
            "database": "PostgreSQL" if DB_BACKEND == "postgresql" else "SQLite",
            "mode": "local",
            "version": VERSION,
            "schema": schema,
        }
        if DB_BACKEND == "postgresql":
            result["pool"] = pool_stats()
        return result
    except Exception as exc:
        logger.warning("Health database probe failed: %s", type(exc).__name__)
        raise HTTPException(503, "Base de données indisponible")
    finally:
        if con is not None:
            con.close()


def _email_otp_hash(user_id: int, code: str) -> str:
    return hmac.new(SECRET, f"email-otp:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _send_customer_pin(destination: str, code: str, language: str = "fr") -> None:
    """Deliver a short-lived customer PIN over configured authenticated SMTP."""
    host = os.getenv("BANK_SMTP_HOST", "").strip()
    sender = os.getenv("BANK_EMAIL_FROM", "").strip()
    username = os.getenv("BANK_SMTP_USERNAME", "").strip()
    password = os.getenv("BANK_SMTP_PASSWORD", "")
    if not host or not sender or not username or not password:
        raise RuntimeError("Authenticated SMTP is not configured. Set host, sender, username and password.")
    port = int(os.getenv("BANK_SMTP_PORT", "587"))
    use_ssl = os.getenv("BANK_SMTP_SSL", "false").lower() in {"1", "true", "yes"}
    msg = EmailMessage()
    msg["Subject"] = {"en": "BankServices — your sign-in code", "ar": "BankServices — رمز تسجيل الدخول"}.get(language, "BankServices — votre code de connexion")
    msg["From"] = sender
    msg["To"] = destination
    bodies = {
        "fr": f"Votre code PIN BankServices est : {code}\n\nCe code expire dans 5 minutes et ne peut être utilisé qu'une seule fois. Ne le communiquez à personne. Si vous n'avez pas demandé ce code, ignorez ce message.",
        "en": f"Your BankServices sign-in PIN is: {code}\n\nThis code expires in 5 minutes and can only be used once. Never share it. If you did not request this code, please ignore this email.",
        "ar": f"رمز تسجيل الدخول إلى BankServices هو: {code}\n\nتنتهي صلاحية هذا الرمز خلال 5 دقائق ويمكن استخدامه مرة واحدة فقط. لا تشاركه مع أي شخص. إذا لم تطلب هذا الرمز، فتجاهل هذه الرسالة.",
    }
    msg.set_content(bodies.get(language, bodies["fr"]))
    timeout = max(3, min(15, int(os.getenv("BANK_SMTP_TIMEOUT", "8"))))
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=timeout) as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(msg)


def _visa_test_pan() -> str:
    """Return a Visa-shaped 16-digit demo value with an intentionally invalid Luhn digit."""
    prefix = "400000" + "".join(str(secrets.randbelow(10)) for _ in range(9))
    total = 0
    for index, char in enumerate(reversed(prefix)):
        digit = int(char)
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    valid_check_digit = (-total) % 10
    return prefix + str((valid_check_digit + 1) % 10)


def _card_fingerprint(pan: str) -> str:
    return hmac.new(SECRET, ("virtual-card:" + pan).encode(), hashlib.sha256).hexdigest()

LOGIN_FAILURE_LIMIT = max(3, int(os.getenv("BANK_LOGIN_FAILURE_LIMIT", "5")))
LOGIN_LOCK_SECONDS = max(60, int(os.getenv("BANK_LOGIN_LOCK_SECONDS", "900")))

@app.post("/api/auth/login")
def login(body: LoginIn, request: Request):
    # Scope throttling to username + source IP to reduce account-lockout abuse.
    username_key = subject_fingerprint(body.username, SECRET)
    client_ip_value = client_ip(request)
    now = time.time()
    failure_status = None
    failure_message = None
    retry = None
    user = None
    with transaction() as con:
        attempt = con.execute(
            "SELECT failed_count,locked_until FROM login_attempts WHERE username_key=? AND client_ip=?",
            (username_key, client_ip_value)
        ).fetchone()
        if attempt and attempt["locked_until"] > now:
            retry = max(1, int(attempt["locked_until"] - now))
            failure_status, failure_message = 429, "Trop de tentatives. Réessayez plus tard."
        else:
            row = con.execute("SELECT * FROM users WHERE username=?", (body.username,)).fetchone()
            if row and row["active"]:
                password_valid = verify_password(body.password, row["password_hash"])
            else:
                # Keep unknown/disabled usernames close to the normal KDF cost to
                # reduce username-enumeration through response timing. The result
                # is deliberately ignored: this hash does not belong to an account.
                verify_password(body.password, DUMMY_PASSWORD_HASH)
                password_valid = False
            portal_roles = {
                'admin': {'ADMIN'},
                'employee': {'MANAGER', 'TELLER'},
                'client': {'CUSTOMER'},
                # Backward compatibility for older clients still using the two old tabs.
                'staff': {'ADMIN', 'MANAGER', 'TELLER'},
                'customer': {'CUSTOMER'},
            }
            portal_valid = bool(row and (body.portal is None or row['role'] in portal_roles[body.portal]))
            valid = bool(password_valid and portal_valid and _verify_mfa_code(con, row, body.totp_code))
            if not valid:
                con.execute("INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)", (row['id'] if row else None, 'AUTH_LOGIN_FAILED', 'WARNING', client_ip_value, safe_log_text(request.headers.get('user-agent',''), 250), 'subject_fingerprint=' + subject_fingerprint(body.username, SECRET)))
                failures = (0 if attempt and attempt["locked_until"] else (attempt["failed_count"] if attempt else 0)) + 1
                locked_until = now + LOGIN_LOCK_SECONDS if failures >= LOGIN_FAILURE_LIMIT else 0
                con.execute(
                    "INSERT INTO login_attempts(username_key,client_ip,failed_count,locked_until,updated_at) VALUES(?,?,?,?,CURRENT_TIMESTAMP) "
                    "ON CONFLICT(username_key,client_ip) DO UPDATE SET failed_count=excluded.failed_count,locked_until=excluded.locked_until,updated_at=CURRENT_TIMESTAMP",
                    (username_key, client_ip_value, failures, locked_until)
                )
                if locked_until:
                    failure_status, failure_message, retry = 429, "Trop de tentatives. Accès temporairement suspendu.", LOGIN_LOCK_SECONDS
                    con.execute(
                        "INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)",
                        (row['id'] if row else None, 'AUTH_LOGIN_LOCKED', 'HIGH', client_ip_value,
                         safe_log_text(request.headers.get('user-agent',''), 250), 'subject_fingerprint=' + subject_fingerprint(body.username, SECRET)),
                    )
                    notify_staff_roles(con, ("ADMIN",), "SECURITY", "Suspension temporaire de connexion",
                                       f"Un identifiant de connexion a atteint la limite de tentatives depuis {safe_log_text(client_ip_value, 64)}.")
                else:
                    failure_status, failure_message = 401, "Identifiants incorrects"
            else:
                con.execute("DELETE FROM login_attempts WHERE username_key=? AND client_ip=?", (username_key, client_ip_value))
                con.execute("INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)", (row['id'], 'AUTH_LOGIN_SUCCESS', 'INFO', client_ip_value, safe_log_text(request.headers.get('user-agent',''), 250), 'portal=' + str(body.portal or 'legacy')))
                # Upgrade legacy/under-cost hashes only after the complete login
                # (including MFA) succeeds. The conditional update avoids overwriting
                # a password changed concurrently by another authenticated session.
                if needs_rehash(row["password_hash"]):
                    upgraded_hash = hash_password(body.password)
                    con.execute(
                        "UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
                        (upgraded_hash, row["id"], row["password_hash"]),
                    )
                    audit(con, row["id"], "PASSWORD_HASH_UPGRADED", "USER", row["id"], "PBKDF2-HMAC-SHA256")
                user={"id":row["id"],"username":row["username"],"role":row["role"],"client_id":row["client_id"]}
    if failure_status:
        headers = {"Retry-After": str(retry)} if retry else None
        raise HTTPException(failure_status, failure_message, headers=headers)
    return {"access_token":issue_token(user, request),"token_type":"bearer","user":user}


@app.get("/api/auth/capabilities")
def auth_capabilities():
    """Expose only locally implemented optional authentication capabilities."""
    return {"email_otp_enabled": bool(os.getenv("BANK_SMTP_HOST", "").strip() and os.getenv("BANK_EMAIL_FROM", "").strip()
                                       and os.getenv("BANK_SMTP_USERNAME", "").strip() and os.getenv("BANK_SMTP_PASSWORD", ""))}


@app.post("/api/auth/email-pin/request", status_code=202)
def request_email_pin(body: EmailOtpRequestIn, request: Request):
    email = body.email.strip().casefold()
    client_ip_value = client_ip(request)
    user = None
    with transaction() as con:
        now = time.time()
        con.execute("DELETE FROM email_otp_challenges WHERE expires_at<? OR (used_at IS NOT NULL AND used_at<?)", (now - 86400, now - 86400))
        matches = con.execute("""SELECT u.id,u.username,c.email FROM users u
            JOIN clients c ON c.id=u.client_id WHERE u.role='CUSTOMER' AND u.active=1
            AND lower(c.email)=? ORDER BY u.id LIMIT 2""", (email,)).fetchall()
        user = matches[0] if len(matches) == 1 else None
        if user:
            if DB_BACKEND == "postgresql":
                con.execute("SELECT id FROM users WHERE id=? FOR UPDATE", (user['id'],)).fetchone()
            recent = con.execute("SELECT created_at FROM email_otp_challenges WHERE user_id=? ORDER BY id DESC LIMIT 1", (user['id'],)).fetchone()
            ip_count = con.execute("SELECT COUNT(*) AS n FROM email_otp_challenges WHERE request_ip=? AND created_at> ?", (client_ip_value, now - 3600)).fetchone()['n']
            try:
                ip_limit = max(5, min(100, int(os.getenv("BANK_EMAIL_PIN_IP_HOURLY_LIMIT", "20"))))
            except ValueError:
                ip_limit = 20
            if (recent and now - float(recent['created_at']) < 60) or ip_count >= ip_limit:
                user = None  # Same public response for unknown and rate-limited addresses.
            else:
                con.execute("UPDATE email_otp_challenges SET used_at=? WHERE user_id=? AND used_at IS NULL", (now, user['id']))
                code = f"{secrets.randbelow(1_000_000):06d}"
                con.execute("""INSERT INTO email_otp_challenges
                    (user_id,email,code_hash,created_at,expires_at,request_ip)
                    VALUES(?,?,?,?,?,?)""", (user['id'], email, _email_otp_hash(user['id'], code), now, now + 300, client_ip_value))
    if user:
        try:
            _send_customer_pin(user['email'], code, body.language)
        except Exception:
            logger.exception("Customer email PIN delivery failed")
            with transaction() as con:
                con.execute("UPDATE email_otp_challenges SET used_at=? WHERE user_id=? AND used_at IS NULL", (time.time(), user['id']))
    return {"accepted": True, "message": "If an active customer account matches this address and email delivery is available, a PIN will be sent."}


@app.post("/api/auth/email-pin/verify")
def verify_email_pin(body: EmailOtpVerifyIn, request: Request):
    email = body.email.strip().casefold()
    now = time.time()
    user = None
    invalid = False
    with transaction() as con:
        row = con.execute("""SELECT ch.id AS challenge_id,ch.user_id,ch.code_hash,ch.expires_at,ch.attempts,
            u.username,u.role,u.client_id,u.active,u.mfa_enabled,u.mfa_secret,u.mfa_last_step,c.id AS customer_id
            FROM email_otp_challenges ch JOIN users u ON u.id=ch.user_id
            JOIN clients c ON c.id=u.client_id
            WHERE lower(ch.email)=? AND ch.used_at IS NULL
            ORDER BY ch.id DESC LIMIT 1""", (email,)).fetchone()
        if not row or not row['active'] or row['role'] != 'CUSTOMER' or row['expires_at'] <= now or row['attempts'] >= 5:
            invalid = True
        else:
            expected = _email_otp_hash(row['user_id'], body.code)
            if not hmac.compare_digest(expected, row['code_hash']):
                con.execute("UPDATE email_otp_challenges SET attempts=attempts+1 WHERE id=? AND used_at IS NULL AND attempts<5", (row['challenge_id'],))
                invalid = True
            elif not _verify_mfa_code(con, row, body.totp_code):
                # A correct email PIN must not provide unlimited guesses at the
                # account's second factor. Every failed verification consumes
                # one of the same five challenge attempts.
                con.execute("UPDATE email_otp_challenges SET attempts=attempts+1 WHERE id=? AND used_at IS NULL AND attempts<5", (row['challenge_id'],))
                invalid = True
            else:
                consumed = con.execute("UPDATE email_otp_challenges SET used_at=? WHERE id=? AND used_at IS NULL AND expires_at>? AND attempts<5", (now, row['challenge_id'], now))
                if consumed.rowcount != 1:
                    invalid = True
                else:
                    verified_now = "CURRENT_TIMESTAMP::text" if DB_BACKEND == "postgresql" else "CURRENT_TIMESTAMP"
                    con.execute(f"UPDATE clients SET email_verified_at=COALESCE(email_verified_at,{verified_now}) WHERE id=?", (row['customer_id'],))
                    con.execute("INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)",
                                (row['user_id'], 'AUTH_EMAIL_PIN_SUCCESS', 'INFO', client_ip(request), safe_log_text(request.headers.get('user-agent',''), 250), 'customer email PIN'))
                    user = {"id": row['user_id'], "username": row['username'], "role": row['role'], "client_id": row['client_id']}
    if invalid or not user:
        raise HTTPException(401, "PIN is invalid or expired")
    return {"access_token": issue_token(user, request), "token_type": "bearer", "user": user}


@app.get("/api/customer/cards/eligible-accounts")
def list_customer_card_eligible_accounts(
    q: str = Query("", min_length=2, max_length=120),
    limit: int = Query(20, ge=1, le=50),
    user=Depends(require_roles("CUSTOMER")),
):
    """Search only this customer's active accounts that do not already have an active card."""
    if not user.get("client_id"):
        raise HTTPException(403, "Customer profile is not linked to an account")
    needle = "%" + q.strip().lower() + "%"
    with managed_connection() as con:
        rows = con.execute(
            "SELECT a.id,a.account_number,a.currency,c.first_name,c.last_name "
            "FROM accounts a JOIN clients c ON c.id=a.client_id "
            "WHERE a.client_id=? AND a.status='ACTIVE' AND c.status='ACTIVE' "
            "AND (LOWER(a.account_number) LIKE ? OR LOWER(c.first_name) LIKE ? "
            "OR LOWER(c.last_name) LIKE ? OR LOWER(c.customer_number) LIKE ?) "
            "AND NOT EXISTS (SELECT 1 FROM virtual_cards vc "
            "WHERE vc.account_id=a.id AND vc.status='ACTIVE') "
            "ORDER BY a.id DESC LIMIT ?",
            (user["client_id"], needle, needle, needle, needle, limit),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/customer/cards")
def list_virtual_cards(user=Depends(current_user)):
    if user['role'] != 'CUSTOMER':
        raise HTTPException(403, "Customer portal only")
    with managed_connection() as con:
        rows = con.execute("""SELECT vc.id,vc.account_id,vc.last4,vc.expiry_month,vc.expiry_year,vc.status,
            vc.created_at,(vc.pan_ciphertext IS NOT NULL) AS pan_available,a.account_number,a.currency FROM virtual_cards vc JOIN accounts a ON a.id=vc.account_id
            WHERE vc.user_id=? ORDER BY vc.created_at DESC""", (user['id'],)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/customer/cards", status_code=201)
def create_virtual_card(body: VirtualCardCreateIn, request: Request, response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    if user['role'] != 'CUSTOMER' or not user.get('client_id'):
        raise HTTPException(403, "Customer portal only")
    pan = _visa_test_pan()
    cvv = f"{secrets.randbelow(1000):03d}"
    now = datetime.now()
    expiry_month = now.month
    expiry_year = now.year + 3
    try:
        encrypted_pan = _encrypt_card_pan(pan)
    except RuntimeError as exc:
        raise HTTPException(503, "Configurez un BANKSERVICES_SECRET unique avant de créer des cartes virtuelles") from exc
    try:
        with transaction() as con:
            account = con.execute("SELECT id,account_number,currency,status FROM accounts WHERE id=? AND client_id=?", (body.account_id, user['client_id'])).fetchone()
            if not account or account['status'] != 'ACTIVE':
                raise HTTPException(404, "Active account not found")
            existing = con.execute("SELECT id FROM virtual_cards WHERE account_id=? AND status='ACTIVE'", (body.account_id,)).fetchone()
            if existing:
                raise HTTPException(409, "An active virtual card already exists for this account")
            client = con.execute("SELECT first_name,last_name FROM clients WHERE id=?", (user['client_id'],)).fetchone()
            fingerprint = _card_fingerprint(pan)
            cur = con.execute("""INSERT INTO virtual_cards(user_id,account_id,pan_fingerprint,last4,expiry_month,expiry_year,pan_ciphertext)
                VALUES(?,?,?,?,?,?,?)""", (user['id'], body.account_id, fingerprint, pan[-4:], expiry_month, expiry_year, encrypted_pan))
            audit(con, user['id'], "VIRTUAL_CARD_ISSUED", "VIRTUAL_CARD", cur.lastrowid, "TEST SIMULATION ONLY; PAN encrypted at rest; CVV never stored")
            con.execute("INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)",
                        (user['id'], 'VIRTUAL_CARD_ISSUED', 'INFO', client_ip(request), safe_log_text(request.headers.get('user-agent',''), 250), 'simulated test card'))
    except _integrity_error_type() as exc:
        raise HTTPException(409, "A card could not be issued because the account already has an active card or its ownership changed") from exc
    return {"id": cur.lastrowid, "network": "VISA TEST", "simulation": True,
            "warning": "SIMULATION ONLY — NOT A REAL PAYMENT CARD",
            "cardholder": f"{client['first_name']} {client['last_name']}",
            "card_number": pan, "cvv": cvv, "expiry_month": expiry_month,
            "expiry_year": expiry_year, "last4": pan[-4:], "currency": account['currency'],
            "account_number": account['account_number']}


@app.post("/api/customer/cards/{card_id}/reveal")
def reveal_virtual_card(card_id: int, body: CardRevealIn, request: Request, response: Response, user=Depends(require_roles('CUSTOMER'))):
    """Reveal a simulated PAN only after password and, when enabled, fresh TOTP."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    too_many = False
    missing = False
    password_invalid = False
    mfa_error = None
    result = None
    with transaction() as con:
        failed = con.execute(
            "SELECT COUNT(*) AS n FROM security_events WHERE user_id=? "
            "AND event_type IN ('VIRTUAL_CARD_PAN_REVEAL_FAILED','VIRTUAL_CARD_MFA_REVEAL_FAILED') AND created_at>=?",
            (user['id'], (datetime.now()-timedelta(minutes=15)).strftime('%Y-%m-%d %H:%M:%S')),
        ).fetchone()['n']
        if int(failed or 0) >= 5:
            too_many = True
        else:
            lock_suffix = " FOR UPDATE OF vc,u" if DB_BACKEND == 'postgresql' else ""
            row = con.execute(
                "SELECT vc.pan_ciphertext,vc.expiry_month,vc.expiry_year,vc.last4,vc.status,"
                "u.password_hash,u.mfa_enabled FROM virtual_cards vc JOIN users u ON u.id=vc.user_id "
                "WHERE vc.id=? AND vc.user_id=?" + lock_suffix,
                (card_id, user['id']),
            ).fetchone()
            if not row or row['status'] != 'ACTIVE' or not row['pan_ciphertext']:
                missing = True
            elif not verify_password(body.password, row['password_hash']):
                password_invalid = True
                con.execute(
                    "INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)",
                    (user['id'], 'VIRTUAL_CARD_PAN_REVEAL_FAILED', 'WARNING', client_ip(request),
                     safe_log_text(request.headers.get('user-agent',''), 250), f'card_id={card_id}'),
                )
            else:
                if row['mfa_enabled']:
                    try:
                        _consume_step_up_totp(con, user['id'], body.totp_code)
                    except HTTPException as exc:
                        mfa_error = exc
                        con.execute(
                            "INSERT INTO security_events(user_id,event_type,severity,source_ip,user_agent,details) VALUES(?,?,?,?,?,?)",
                            (user['id'], 'VIRTUAL_CARD_MFA_REVEAL_FAILED', 'WARNING', client_ip(request),
                             safe_log_text(request.headers.get('user-agent',''), 250), f'card_id={card_id}'),
                        )
                if mfa_error is None:
                    try:
                        pan = _decrypt_card_pan(row['pan_ciphertext'])
                    except Exception as exc:
                        logger.exception("Virtual card PAN decryption failed")
                        raise HTTPException(503, "Impossible de déchiffrer la carte; vérifiez la clé BANKSERVICES_SECRET") from exc
                    audit(con, user['id'], 'VIRTUAL_CARD_PAN_REVEALED', 'VIRTUAL_CARD', card_id,
                          'Simulated PAN revealed after password re-authentication and fresh TOTP when MFA is enabled; CVV is never stored')
                    result = {
                        "card_number": pan, "last4": row['last4'],
                        "expiry_month": row['expiry_month'], "expiry_year": row['expiry_year'],
                        "cvv": None,
                        "message": "PAN decrypted for this authenticated request. CVV is not stored and cannot be retrieved.",
                    }
    if too_many:
        raise HTTPException(429, "Trop de tentatives; réessayez dans 15 minutes")
    if missing:
        raise HTTPException(404, "Carte active ou numéro chiffré introuvable")
    if password_invalid:
        raise HTTPException(401, "Mot de passe incorrect")
    if mfa_error is not None:
        raise mfa_error
    if result is None:
        raise HTTPException(401, "Réauthentification requise")
    return result


@app.delete("/api/customer/cards/{card_id}")
def revoke_virtual_card(card_id: int, user=Depends(current_user)):
    if user['role'] != 'CUSTOMER':
        raise HTTPException(403, "Customer portal only")
    with transaction() as con:
        changed = con.execute("UPDATE virtual_cards SET status='REVOKED',revoked_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=? AND status='ACTIVE'", (card_id, user['id']))
        if changed.rowcount != 1:
            raise HTTPException(404, "Active card not found")
        audit(con, user['id'], "VIRTUAL_CARD_REVOKED", "VIRTUAL_CARD", card_id)
    return {"revoked": True, "card_id": card_id}


@app.get("/api/auth/mfa/status")
def mfa_status(user=Depends(current_user)):
    with managed_connection() as con:
        remaining = con.execute(
            "SELECT COUNT(*) AS n FROM mfa_recovery_codes WHERE user_id=? AND used_at IS NULL",
            (user["id"],),
        ).fetchone()["n"]
        account = con.execute("SELECT mfa_enabled FROM users WHERE id=?", (user["id"],)).fetchone()
    if not account:
        raise HTTPException(404, "Utilisateur introuvable")
    return {"enabled": bool(account["mfa_enabled"]), "recovery_codes_remaining": remaining}

@app.post("/api/auth/mfa/setup")
def mfa_setup(response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    issuer = "SEREVA BANK"
    uri = f"otpauth://totp/{issuer}:{user['username']}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=3)
    qr.add_data(uri); qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO(); image.save(buffer, format="PNG")
    with transaction() as con:
        con.execute("UPDATE users SET mfa_pending_secret=? WHERE id=?", (_encrypt_mfa_secret(secret), user["id"]))
        audit(con, user["id"], "MFA_SETUP_STARTED", "USER", user["id"])
    return {"secret": secret, "otpauth_uri": uri, "qr_data_url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()}

@app.post("/api/auth/mfa/enable")
def mfa_enable(body: MfaCodeIn, response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    recovery = [secrets.token_hex(4).upper() + "-" + secrets.token_hex(4).upper() for _ in range(8)]
    with transaction() as con:
        row = con.execute("SELECT mfa_pending_secret,mfa_enabled FROM users WHERE id=?", (user["id"],)).fetchone()
        if not row or not row["mfa_pending_secret"]:
            raise HTTPException(400, "Commencez d'abord la configuration MFA")
        secret = _decrypt_mfa_secret(row["mfa_pending_secret"])
        accepted_step = _matching_totp_step(secret, body.code)
        if accepted_step is None:
            raise HTTPException(400, "Code TOTP invalide")
        con.execute("UPDATE users SET mfa_enabled=1,mfa_secret=mfa_pending_secret,mfa_pending_secret=NULL,mfa_last_step=? WHERE id=?", (accepted_step, user["id"]))
        con.execute("DELETE FROM mfa_recovery_codes WHERE user_id=?", (user["id"],))
        for code in recovery:
            con.execute("INSERT INTO mfa_recovery_codes(user_id,code_hash) VALUES(?,?)", (user["id"], hashlib.sha256(code.encode()).hexdigest()))
        con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND token_id<>? AND revoked_at IS NULL", (user["id"], user["token_id"]))
        audit(con, user["id"], "MFA_ENABLED", "USER", user["id"])
    return {"enabled": True, "recovery_codes": recovery, "warning": "Conservez ces codes hors ligne. Ils ne seront plus affichés."}

@app.post("/api/auth/mfa/disable")
def mfa_disable(body: MfaDisableIn, user=Depends(current_user)):
    with transaction() as con:
        row = con.execute("SELECT password_hash,mfa_enabled,mfa_secret FROM users WHERE id=?", (user["id"],)).fetchone()
        if not row or not verify_password(body.password, row["password_hash"]):
            raise HTTPException(400, "Mot de passe incorrect")
        if not row["mfa_enabled"]:
            raise HTTPException(400, "MFA n'est pas activée")
        try:
            _consume_step_up_totp(con, user["id"], body.code)
        except HTTPException as exc:
            # A replayed TOTP is rejected, never reinterpreted as a recovery code.
            if exc.status_code == 409:
                raise
            valid_recovery = exc.status_code == 401 and _consume_recovery_code(con, user["id"], body.code)
            if not valid_recovery:
                raise HTTPException(400, "Code MFA incorrect") from exc
        con.execute("UPDATE users SET mfa_enabled=0,mfa_secret=NULL,mfa_pending_secret=NULL WHERE id=?", (user["id"],))
        con.execute("DELETE FROM mfa_recovery_codes WHERE user_id=?", (user["id"],))
        con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND revoked_at IS NULL", (user["id"],))
        audit(con, user["id"], "MFA_DISABLED", "USER", user["id"])
    return {"disabled": True, "sessions_revoked": True}

@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return {k:v for k,v in user.items() if k not in ("token_id", "session_id")}

@app.get("/api/customer/profile")
def customer_profile(user=Depends(require_roles('CUSTOMER'))):
    con = connect()
    row = con.execute(
        "SELECT c.id,c.customer_number,c.first_name,c.last_name,c.email,c.phone,c.status,c.created_at,"
        "(SELECT COUNT(*) FROM accounts a WHERE a.client_id=c.id) account_count "
        "FROM clients c WHERE c.id=?", (user['client_id'],)
    ).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "Profil client introuvable")
    currency_rows = con.execute(
        "SELECT currency,COALESCE(SUM(balance_cents),0) balance_cents FROM accounts "
        "WHERE client_id=? GROUP BY currency", (user['client_id'],)
    ).fetchall()
    con.close()
    result = dict(row)
    result['balances'] = {item['currency']: int(item['balance_cents']) / 100 for item in currency_rows}
    # A personal profile exposes only currencies backed by the customer's
    # actual accounts; do not manufacture zero-value EUR/DZD entries.
    result['balance'] = result['balances'].get('DZD', 0.0)
    return result

@app.put("/api/customer/profile")
def update_customer_profile(body: CustomerProfileUpdateIn, user=Depends(require_roles('CUSTOMER'))):
    try:
        with transaction() as con:
            cur = con.execute("UPDATE clients SET email=?,phone=? WHERE id=? AND status='ACTIVE'", (body.email.strip(), body.phone.strip(), user['client_id']))
            if not cur.rowcount:
                raise HTTPException(404, "Profil client introuvable ou inactif")
            audit(con, user['id'], 'CUSTOMER_PROFILE_UPDATED', 'CLIENT', user['client_id'], 'email/phone updated by customer')
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Cette adresse e-mail est déjà utilisée")
    return {"message":"Profil mis à jour"}

@app.post("/api/customer/transfer-requests", status_code=202)
def customer_transfer_request(body: CustomerTransferIn, user=Depends(require_roles('CUSTOMER'))):
    cents = money_to_cents(body.amount)
    key = body.idempotency_key or str(uuid.uuid4())
    fingerprint = hashlib.sha256(json.dumps({"source":body.source_account_id,"destination":body.destination_account_number.strip().upper(),"amount_cents":cents,"description":body.description}, sort_keys=True).encode()).hexdigest()
    with transaction() as con:
        lock_idempotency_key(con, key)
        previous = con.execute("SELECT id,reference,request_hash,status,requested_by FROM approval_requests WHERE idempotency_key=?", (key,)).fetchone()
        if previous:
            if previous['requested_by'] != user['id']:
                raise HTTPException(409, "Clé d'idempotence déjà utilisée")
            if previous['request_hash'] != fingerprint:
                raise HTTPException(409, "Clé d'idempotence déjà utilisée pour une autre demande")
            return JSONResponse(status_code=202, content={"approval_id":previous['id'],"reference":previous['reference'],"status":previous['status'],"message":"Demande déjà enregistrée"})
        if TRANSFER_REQUIRES_MFA:
            _consume_step_up_totp(con, user['id'], body.totp_code)
        src = con.execute("SELECT * FROM accounts WHERE id=? AND client_id=?", (body.source_account_id, user['client_id'])).fetchone()
        dst = con.execute("SELECT * FROM accounts WHERE account_number=?", (body.destination_account_number.strip().upper(),)).fetchone()
        if not src:
            raise HTTPException(404, "Compte source introuvable")
        if not dst:
            raise HTTPException(404, "Compte bénéficiaire introuvable")
        if src['id'] == dst['id']:
            raise HTTPException(400, "Le compte bénéficiaire doit être différent")
        if src['status'] != 'ACTIVE' or dst['status'] != 'ACTIVE':
            raise HTTPException(409, "Les deux comptes doivent être actifs")
        if src['branch_id'] != dst['branch_id']:
            raise HTTPException(409, "Les virements inter-agences ne sont pas encore activés")
        if src['currency'] != dst['currency']:
            raise HTTPException(409, "Les devises des comptes doivent être identiques")
        if src['balance_cents'] < cents:
            raise HTTPException(400, "Solde insuffisant")
        check_customer_transfer_limit(con, user['client_id'], cents, src['currency'])
        ref = 'AP-' + uuid.uuid4().hex[:12].upper()
        cur = con.execute("INSERT INTO approval_requests(reference,request_type,source_account_id,destination_account_id,amount_cents,description,idempotency_key,request_hash,requested_by,currency) VALUES(?,?,?,?,?,?,?,?,?,?)", (ref,'TRANSFER',src['id'],dst['id'],cents,body.description,key,fingerprint,user['id'],src['currency']))
        saved_beneficiary = con.execute("SELECT created_at FROM beneficiaries WHERE user_id=? AND destination_account_id=? AND status='VERIFIED'", (user['id'], dst['id'])).fetchone()
        risk_score, risk_reasons = record_transfer_risk(con, user_id=user['id'], approval_id=cur.lastrowid, cents=cents, source_balance=src['balance_cents'], beneficiary_created_at=saved_beneficiary['created_at'] if saved_beneficiary else None)
        audit(con, user['id'], 'CUSTOMER_TRANSFER_REQUESTED', 'APPROVAL_REQUEST', cur.lastrowid, ref)
        notify_staff_roles(con, ('ADMIN','MANAGER'), 'APPROVAL', 'Demande de virement client', f'La demande {ref} nécessite une validation.', src['branch_id'], 'APPROVAL_REQUEST', cur.lastrowid)
        notify_user(con, user['id'], 'APPROVAL', 'Demande de virement envoyée', f'Votre demande {ref} est en attente de validation. Aucun solde n’a été modifié.', 'APPROVAL_REQUEST', cur.lastrowid)
        return JSONResponse(status_code=202, content={"approval_id":cur.lastrowid,"reference":ref,"status":"PENDING","message":"Demande envoyée pour validation. Aucun solde n'a été modifié."})

@app.get("/api/customer/transfer-requests")
def customer_transfer_requests(user=Depends(require_roles('CUSTOMER'))):
    con = connect()
    rows = con.execute("SELECT r.id,r.reference,r.amount_cents,r.currency,r.description,r.status,r.created_at,r.reviewed_at,s.account_number source_number,d.account_number destination_number,m.username reviewer,r.review_note FROM approval_requests r JOIN accounts s ON s.id=r.source_account_id JOIN accounts d ON d.id=r.destination_account_id LEFT JOIN users m ON m.id=r.reviewed_by WHERE r.requested_by=? ORDER BY r.id DESC LIMIT 100", (user['id'],)).fetchall()
    con.close()
    return [dict(r, amount=r['amount_cents']/100) for r in rows]

@app.get("/api/auth/sessions")
def list_auth_sessions(user=Depends(current_user)):
    con = connect()
    rows = con.execute("SELECT id,client_ip,user_agent,created_at,last_seen_at,expires_at,token_id=? AS current FROM auth_sessions WHERE user_id=? AND revoked_at IS NULL AND expires_at>? ORDER BY created_at DESC",
                       (user["token_id"], user["id"], time.time())).fetchall()
    con.close()
    return {"items":[dict(r) for r in rows]}

@app.delete("/api/auth/sessions/{session_id}")
def revoke_auth_session(session_id: int, user=Depends(current_user)):
    with transaction() as con:
        cur = con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=? AND revoked_at IS NULL", (session_id, user["id"]))
        if not cur.rowcount:
            raise HTTPException(404, "Session introuvable ou déjà révoquée")
        audit(con, user["id"], "SESSION_REVOKED", "AUTH_SESSION", session_id)
    return {"revoked": True, "session_id": session_id}

@app.delete("/api/auth/sessions")
def revoke_all_other_sessions(user=Depends(current_user)):
    with transaction() as con:
        cur = con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND token_id<>? AND revoked_at IS NULL", (user["id"], user["token_id"]))
        audit(con, user["id"], "OTHER_SESSIONS_REVOKED", "USER", user["id"], str(cur.rowcount))
    return {"revoked_count": cur.rowcount}

@app.post("/api/auth/logout")
def logout(user=Depends(current_user)):
    with transaction() as con:
        con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=? AND revoked_at IS NULL", (user["session_id"], user["id"]))
        audit(con, user["id"], "LOGOUT", "AUTH_SESSION", user["session_id"])
    return {"logged_out": True}

@app.post("/api/auth/change-password")
def change_password(body: PasswordChangeIn, user=Depends(current_user)):
    with transaction() as con:
        row = con.execute("SELECT password_hash FROM users WHERE id=?", (user["id"],)).fetchone()
        if not row or not verify_password(body.current_password, row["password_hash"]):
            raise HTTPException(400, "Mot de passe actuel incorrect")
        if body.current_password == body.new_password:
            raise HTTPException(400, "Le nouveau mot de passe doit être différent")
        con.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(body.new_password), user["id"]))
        con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND revoked_at IS NULL", (user["id"],))
        audit(con, user["id"], "PASSWORD_CHANGED", "USER", user["id"])
    return {"password_changed": True, "sessions_revoked": True}

@app.get("/api/users")
def list_staff_users(
    q: str = Query("", max_length=120),
    role: str = Query("ALL", pattern=r"^(ALL|ADMIN|MANAGER|TELLER)$"),
    status: str = Query("ALL", pattern=r"^(ALL|ACTIVE|INACTIVE)$"),
    branch_id: int | None = Query(default=None, gt=0),
    limit: int = Query(100, ge=1, le=500),
    user=Depends(require_roles('ADMIN')),
):
    """Search and filter staff without exposing password hashes or customer logins."""
    term = f"%{q.strip().lower()}%"
    sql = ("SELECT u.id,u.username,u.role,u.active,u.branch_id,b.name branch_name,b.code branch_code "
           "FROM users u LEFT JOIN branches b ON b.id=u.branch_id "
           "WHERE u.role IN ('ADMIN','MANAGER','TELLER') "
           "AND lower(u.username || ' ' || u.role || ' ' || COALESCE(b.name,'')) LIKE ?")
    args: list[Any] = [term]
    if role != "ALL":
        sql += " AND u.role=?"
        args.append(role)
    if status != "ALL":
        sql += " AND u.active=?"
        args.append(1 if status == "ACTIVE" else 0)
    if branch_id is not None:
        sql += " AND u.branch_id=?"
        args.append(branch_id)
    with managed_connection() as con:
        rows = con.execute(sql + " ORDER BY COALESCE(b.name,''),u.role,u.username LIMIT ?", [*args, limit]).fetchall()
    return [dict(row) for row in rows]

@app.post("/api/users", status_code=201)
def create_staff_user(body: StaffUserIn, user=Depends(require_roles('ADMIN'))):
    """Only an administrator can provision staff accounts; customer accounts are separate."""
    if body.role == 'ADMIN':
        raise HTTPException(400, "La création d'un autre ADMIN doit être effectuée hors de cette interface de démonstration")
    try:
        with transaction() as tx:
            branch_id = body.branch_id
            if branch_id is None:
                branch_id = tx.execute("SELECT id FROM branches WHERE code='HQ'").fetchone()['id']
            if not tx.execute("SELECT id FROM branches WHERE id=? AND active=1", (branch_id,)).fetchone():
                raise HTTPException(400, "Agence inexistante ou inactive")
            cur=tx.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?)",
                           (body.username,hash_password(body.password),body.role,branch_id))
            audit(tx,user['id'],'STAFF_USER_CREATED','USER',cur.lastrowid,body.role)
            return {"id":cur.lastrowid,"username":body.username,"role":body.role,"active":1,"branch_id":branch_id}
    except Exception as exc:
        if 'UNIQUE constraint failed' in str(exc):
            raise HTTPException(409,"Identifiant déjà utilisé")
        raise

@app.patch("/api/users/{target_id}/status")
def set_staff_user_status(target_id: int, active: bool, user=Depends(require_roles('ADMIN'))):
    if target_id == user['id'] and not active:
        raise HTTPException(400,"Vous ne pouvez pas désactiver votre propre session administrateur")
    with transaction() as con:
        target=con.execute("SELECT id,role,active FROM users WHERE id=? AND role IN ('ADMIN','MANAGER','TELLER')",(target_id,)).fetchone()
        if not target:
            raise HTTPException(404,"Compte employé introuvable")
        if target['role']=='ADMIN' and not active and target['active']:
            count=con.execute("SELECT COUNT(*) FROM users WHERE role='ADMIN' AND active=1").fetchone()[0]
            if count <= 1:
                raise HTTPException(409,"Impossible de désactiver le dernier ADMIN actif")
        con.execute("UPDATE users SET active=? WHERE id=?",(1 if active else 0,target_id))
        if not active:
            con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND revoked_at IS NULL", (target_id,))
        audit(con,user['id'],'STAFF_USER_ACTIVATED' if active else 'STAFF_USER_DEACTIVATED','USER',target_id)
    return {"id":target_id,"active":bool(active)}

@app.patch("/api/users/{target_id}/branch")
def reassign_staff_branch(target_id: int, branch_id: int, user=Depends(require_roles('ADMIN'))):
    with transaction() as con:
        target=con.execute("SELECT id,role FROM users WHERE id=? AND role IN ('ADMIN','MANAGER','TELLER')",(target_id,)).fetchone()
        if not target: raise HTTPException(404,"Employé introuvable")
        branch=con.execute("SELECT id,active FROM branches WHERE id=?",(branch_id,)).fetchone()
        if not branch or not branch['active']: raise HTTPException(400,"Agence inexistante ou inactive")
        con.execute("UPDATE users SET branch_id=? WHERE id=?",(branch_id,target_id))
        audit(con,user['id'],'STAFF_BRANCH_CHANGED','USER',target_id,str(branch_id))
    return {"id":target_id,"branch_id":branch_id}

@app.get("/api/branches")
def list_branches(
    q: str = Query("", max_length=120),
    status: str = Query("ALL", pattern=r"^(ALL|ACTIVE|INACTIVE)$"),
    limit: int = Query(100, ge=1, le=500),
    user=Depends(current_user),
):
    """List only the caller's permitted branches with compact staff counts and server-side search."""
    sql = ("SELECT b.*,(SELECT COUNT(*) FROM users u WHERE u.branch_id=b.id AND u.active=1 "
           "AND u.role IN ('ADMIN','MANAGER','TELLER')) AS active_staff_count "
           "FROM branches b WHERE lower(b.code || ' ' || b.name || ' ' || COALESCE(b.address,'')) LIKE ?")
    args: list[Any] = [f"%{q.strip().lower()}%"]
    if user['role'] != 'ADMIN':
        sql += " AND b.id=?"
        args.append(user.get('branch_id'))
    if status != "ALL":
        sql += " AND b.active=?"
        args.append(1 if status == "ACTIVE" else 0)
    with managed_connection() as con:
        rows=con.execute(sql + " ORDER BY b.active DESC,b.name LIMIT ?", [*args, limit]).fetchall()
    return [dict(row) for row in rows]

@app.post("/api/branches", status_code=201)
def create_branch(body: BranchIn, user=Depends(require_roles('ADMIN'))):
    try:
        with transaction() as con:
            cur=con.execute("INSERT INTO branches(code,name,address) VALUES(?,?,?)", (body.code,body.name,body.address))
            audit(con,user['id'],'BRANCH_CREATED','BRANCH',cur.lastrowid,body.code)
            return {"id":cur.lastrowid,"code":body.code,"name":body.name,"active":1}
    except Exception as exc:
        if 'UNIQUE constraint failed' in str(exc): raise HTTPException(409,"Code agence déjà utilisé")
        raise

@app.patch("/api/branches/{branch_id}/status")
def set_branch_status(branch_id: int, active: bool, user=Depends(require_roles('ADMIN'))):
    with transaction() as con:
        row=con.execute("SELECT id,active FROM branches WHERE id=?",(branch_id,)).fetchone()
        if not row: raise HTTPException(404,"Agence introuvable")
        if not active:
            staff=con.execute("SELECT COUNT(*) FROM users WHERE branch_id=? AND active=1",(branch_id,)).fetchone()[0]
            if staff: raise HTTPException(409,"Réaffectez les employés avant de désactiver cette agence")
        con.execute("UPDATE branches SET active=? WHERE id=?",(int(active),branch_id))
        audit(con,user['id'],'BRANCH_STATUS_CHANGED','BRANCH',branch_id,str(active))
    return {"id":branch_id,"active":bool(active)}

@app.get("/api/dashboard")
def dashboard(user=Depends(current_user)):
    con=connect()
    where="WHERE client_id=?" if user["role"]=="CUSTOMER" else ("WHERE branch_id=?" if user["role"]!="ADMIN" else "")
    args=(user["client_id"],) if user["role"]=="CUSTOMER" else ((user.get("branch_id"),) if user["role"]!="ADMIN" else ())
    stats=con.execute(
        f"SELECT COUNT(*) accounts, COALESCE(SUM(CASE WHEN status='ACTIVE' THEN 1 ELSE 0 END),0) active_accounts FROM accounts {where}",
        args,
    ).fetchone()
    currency_rows=con.execute(
        f"SELECT currency,COALESCE(SUM(balance_cents),0) balance_cents FROM accounts {where} GROUP BY currency", args
    ).fetchall()
    balances_by_currency={row['currency']: int(row['balance_cents'])/100 for row in currency_rows}
    active_currency_rows = con.execute("SELECT code FROM currencies WHERE active=1 ORDER BY code").fetchall()
    # Customers see only currencies for which they actually own an account.
    # Staff dashboards retain zero-value catalogue entries for operational
    # reporting, but those placeholders must never leak into a customer's
    # personal balance summary.
    if user["role"] != "CUSTOMER":
        for currency_row in active_currency_rows:
            balances_by_currency.setdefault(currency_row['code'], 0.0)
        balances_by_currency.setdefault('DZD', 0.0)
        balances_by_currency.setdefault('EUR', 0.0)
    clients=con.execute("SELECT COUNT(*) FROM clients WHERE branch_id=?",(user.get("branch_id"),)).fetchone()[0] if user["role"] not in ("CUSTOMER","ADMIN") else (con.execute("SELECT COUNT(*) FROM clients").fetchone()[0] if user["role"]=="ADMIN" else 1)
    tx=con.execute("SELECT COUNT(DISTINCT t.id) FROM transactions t JOIN accounts a ON a.id=t.source_account_id OR a.id=t.destination_account_id WHERE a.client_id=?",(user["client_id"],)).fetchone()[0] if user["role"]=="CUSTOMER" else (con.execute("SELECT COUNT(*) FROM transactions t LEFT JOIN accounts a ON a.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id WHERE a.branch_id=? OR d.branch_id=?",(user.get("branch_id"),user.get("branch_id"))).fetchone()[0] if user["role"]!="ADMIN" else con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
    if user["role"] == "ADMIN":
        pending=con.execute("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING'").fetchone()[0]
        branches=con.execute("SELECT COUNT(*) FROM branches WHERE active=1").fetchone()[0]
    elif user["role"] == "MANAGER":
        pending=con.execute("SELECT COUNT(DISTINCT r.id) FROM approval_requests r JOIN accounts a ON a.id=r.source_account_id WHERE r.status='PENDING' AND a.branch_id=?",(user.get("branch_id"),)).fetchone()[0]
        branches=0
    elif user["role"] == "CUSTOMER":
        pending=con.execute("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING' AND requested_by=?",(user["id"],)).fetchone()[0]
        branches=0
    else:
        pending=0
        branches=0
    if user["role"]=="CUSTOMER":
        recent=con.execute("SELECT t.*,s.account_number source_number,d.account_number destination_number FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id WHERE s.client_id=? OR d.client_id=? ORDER BY t.id DESC LIMIT 6",(user["client_id"],user["client_id"])).fetchall()
    elif user["role"] == "ADMIN":
        recent=con.execute("SELECT t.*,s.account_number source_number,d.account_number destination_number FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id ORDER BY t.id DESC LIMIT 6").fetchall()
    else:
        recent=con.execute("SELECT t.*,s.account_number source_number,d.account_number destination_number FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id WHERE s.branch_id=? OR d.branch_id=? ORDER BY t.id DESC LIMIT 6",(user.get("branch_id"),user.get("branch_id"))).fetchall()
    con.close()
    return {
        "customers": clients,
        "accounts": stats["accounts"],
        "active_accounts": stats["active_accounts"],
        "balance": balances_by_currency.get('DZD', 0.0),
        "balances_by_currency": balances_by_currency,
        "active_currencies": [row['code'] for row in active_currency_rows],
        "transactions": tx,
        "pending_approvals": pending,
        "branches": branches,
        "recent": [dict(x) for x in recent],
    }

@app.get("/api/accounts")
def list_accounts(
    q: str = Query("", max_length=120),
    status: str = Query("ALL", pattern=r"^(ALL|ACTIVE|FROZEN|CLOSED)$"),
    currency: str = Query("ALL", pattern=r"^(ALL|[A-Z]{3})$"),
    account_type: str = Query("ALL", pattern=r"^(ALL|COURANT|EPARGNE)$"),
    branch_id: int | None = Query(default=None, gt=0),
    limit: int = Query(1000, ge=1, le=1000),
    user=Depends(current_user),
):
    con=connect()
    needle="%"+q.strip().lower()+"%"
    sql="SELECT a.*,c.first_name,c.last_name,c.customer_number,c.email,c.phone FROM accounts a JOIN clients c ON c.id=a.client_id WHERE (LOWER(a.account_number) LIKE ? OR LOWER(c.first_name) LIKE ? OR LOWER(c.last_name) LIKE ? OR LOWER(c.customer_number) LIKE ? OR LOWER(c.email) LIKE ? OR LOWER(c.phone) LIKE ?)"
    args=[needle]*6
    if status!='ALL': sql += " AND a.status=?"; args.append(status)
    if currency!='ALL':
        catalog = con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (currency,)).fetchone()
        if not catalog:
            con.close()
            raise HTTPException(422, "Devise inactive ou inconnue")
        sql += " AND a.currency=?"; args.append(currency)
    if account_type!='ALL': sql += " AND a.account_type=?"; args.append(account_type)
    if user['role']=='CUSTOMER': sql += " AND c.id=?"; args.append(user['client_id'])
    elif user['role']!='ADMIN': sql += " AND a.branch_id=?"; args.append(user.get('branch_id'))
    elif branch_id is not None: sql += " AND a.branch_id=?"; args.append(branch_id)
    rows=con.execute(sql+" ORDER BY a.id DESC LIMIT ?", [*args, limit]).fetchall(); con.close()
    return [dict(r,balance=r['balance_cents']/100) for r in rows]

@app.post("/api/accounts")
def create_account(body: AccountIn,user=Depends(require_roles('ADMIN','MANAGER'))):
    if body.account_type not in ('COURANT','EPARGNE'): raise HTTPException(400,"Type de compte invalide")
    con=connect()
    try:
        client=con.execute("SELECT id,branch_id,status FROM clients WHERE id=?",(body.client_id,)).fetchone()
        if not client or client['status']!='ACTIVE': raise HTTPException(404,"Client introuvable ou inactif")
        assert_client_branch_access(user,client)
        currency_row = con.execute("SELECT code FROM currencies WHERE code=? AND active=1", (body.currency,)).fetchone()
        if not currency_row:
            raise HTTPException(422, "Devise inactive ou inconnue")
        # Keep established DZD/EUR account number prefixes stable; custom
        # three-letter codes use their own ISO-style prefix.
        prefix = {"DZD": "DZ", "EUR": "EU"}.get(body.currency, body.currency)
        number=prefix+'-'+('CC' if body.account_type=='COURANT' else 'EP')+'-'+secrets.token_hex(4).upper()
        cur=con.execute("INSERT INTO accounts(account_number,client_id,account_type,currency,branch_id) VALUES(?,?,?,?,(SELECT branch_id FROM clients WHERE id=?))",(number,body.client_id,body.account_type,body.currency,body.client_id)); audit(con,user['id'],'ACCOUNT_CREATED','ACCOUNT',cur.lastrowid,f"{number};currency={body.currency}"); con.commit(); return {"id":cur.lastrowid,"account_number":number,"currency":body.currency}
    except HTTPException: con.rollback(); raise
    finally: con.close()

@app.patch("/api/accounts/{account_id}/status")
def update_account_status(account_id: int, status: str, user=Depends(require_roles('ADMIN','MANAGER'))):
    if status not in ('ACTIVE','FROZEN','CLOSED'): raise HTTPException(400,"Statut invalide")
    with transaction() as con:
        target=con.execute("SELECT id,branch_id FROM accounts WHERE id=?",(account_id,)).fetchone()
        if not target: raise HTTPException(404,"Compte introuvable")
        assert_branch_access(user,target)
        cur=con.execute("UPDATE accounts SET status=?,version=version+1 WHERE id=?",(status,account_id))
        if not cur.rowcount: raise HTTPException(404,"Compte introuvable")
        audit(con,user['id'],'ACCOUNT_STATUS_CHANGED','ACCOUNT',account_id,status)
        owner=con.execute("SELECT client_id,account_number FROM accounts WHERE id=?",(account_id,)).fetchone()
        notify_client_users(con,owner['client_id'],'ACCOUNT','Statut du compte modifié',f'Le compte {owner["account_number"]} est maintenant {status}.','ACCOUNT',account_id)
    return {"message":"Statut du compte mis à jour"}

MAX_TRANSACTION_EXPORT_ROWS = 10000


def _transaction_search_parts(account_id, transaction_type, q, date_from, date_to, user):
    """Build one authorization-scoped SQL filter shared by list and export routes."""
    allowed_types = {"OPENING", "DEPOSIT", "WITHDRAWAL", "TRANSFER", "INTEREST", "FEE"}
    normalized_type = transaction_type.strip().upper() if transaction_type else None
    if normalized_type and normalized_type not in allowed_types:
        raise HTTPException(400, "Type de transaction invalide")

    for label, value in (("date_from", date_from), ("date_to", date_to)):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError as exc:
                raise HTTPException(400, f"{label} doit respecter YYYY-MM-DD") from exc
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "date_from doit être antérieure ou égale à date_to")

    where = ["1=1"]
    args: list[object] = []
    if account_id is not None:
        where.append("(t.source_account_id=? OR t.destination_account_id=?)")
        args.extend((account_id, account_id))
    if normalized_type:
        where.append("t.transaction_type=?")
        args.append(normalized_type)
    if q and q.strip():
        needle = "%" + q.strip().casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append(
            "(LOWER(COALESCE(t.reference,'')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(s.account_number,'')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(d.account_number,'')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(t.description,'')) LIKE ? ESCAPE '\\')"
        )
        args.extend((needle, needle, needle, needle))
    date_expr = date_expression("t.created_at")
    date_parameter = "CAST(? AS DATE)" if DB_BACKEND == "postgresql" else "?"
    if date_from:
        where.append(f"{date_expr} >= {date_parameter}")
        args.append(date_from)
    if date_to:
        where.append(f"{date_expr} <= {date_parameter}")
        args.append(date_to)

    # The user's access scope is part of the SQL filter, before COUNT and SELECT.
    if user["role"] == "CUSTOMER":
        where.append("(s.client_id=? OR d.client_id=?)")
        args.extend((user["client_id"], user["client_id"]))
    elif user["role"] != "ADMIN":
        branch_id = user.get("branch_id")
        if branch_id is None:
            where.append("1=0")
        else:
            where.append("(s.branch_id=? OR d.branch_id=?)")
            args.extend((branch_id, branch_id))

    joins = (
        " FROM transactions t "
        "LEFT JOIN accounts s ON s.id=t.source_account_id "
        "LEFT JOIN accounts d ON d.id=t.destination_account_id "
    )
    return joins, " AND ".join(where), args


def _csv_safe_cell(value):
    """Prevent spreadsheet formula execution when opening exported CSV files."""
    text = "" if value is None else str(value)
    if text.startswith(("\t", "\r", "\n")) or re.match(r"^[\s]*[=+\-@]", text):
        return "'" + text
    return text


@app.get("/api/transactions")
def transactions(
    account_id: int | None = Query(default=None, gt=0),
    transaction_type: str | None = Query(default=None, max_length=40),
    q: str | None = Query(default=None, max_length=120),
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    limit: int | None = Query(default=None, ge=1, le=200),
    offset: int | None = Query(default=None, ge=0),
    user=Depends(current_user),
):
    """Search transactions; opt into paginated metadata with limit and/or offset."""
    pagination_requested = limit is not None or offset is not None
    page_limit = 50 if limit is None else limit
    page_offset = 0 if offset is None else offset
    joins, clause, args = _transaction_search_parts(account_id, transaction_type, q, date_from, date_to, user)
    con = connect()
    try:
        total = int(con.execute("SELECT COUNT(*)" + joins + "WHERE " + clause, args).fetchone()[0]) if pagination_requested else None
        query_limit = page_limit if pagination_requested else 250
        query_offset = page_offset if pagination_requested else 0
        rows = con.execute(
            "SELECT t.*,s.account_number source_number,d.account_number destination_number" + joins
            + "WHERE " + clause + " ORDER BY t.id DESC LIMIT ? OFFSET ?",
            args + [query_limit, query_offset],
        ).fetchall()
        items = [dict(row, amount=int(row["amount_cents"]) / 100) for row in rows]
        if not pagination_requested:
            return items
        return {
            "items": items,
            "total": total,
            "limit": page_limit,
            "offset": page_offset,
            "has_more": page_offset + len(items) < total,
        }
    finally:
        con.close()


@app.get("/api/transactions/export.csv")
def export_transactions_csv(
    account_id: int | None = Query(default=None, gt=0),
    transaction_type: str | None = Query(default=None, max_length=40),
    q: str | None = Query(default=None, max_length=120),
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    user=Depends(current_user),
):
    """Export the complete filtered result, with authorization and a hard row cap."""
    max_export_rows = MAX_TRANSACTION_EXPORT_ROWS
    joins, clause, args = _transaction_search_parts(account_id, transaction_type, q, date_from, date_to, user)
    con = connect()
    try:
        # Fetch only one row beyond the cap. A single statement avoids a COUNT/SELECT
        # race where a concurrent insert could otherwise create a silently partial file.
        rows = con.execute(
            "SELECT t.reference,t.created_at,t.transaction_type,s.account_number source_number,"
            "d.account_number destination_number,t.amount_cents,t.currency,t.status,t.description" + joins
            + "WHERE " + clause + " ORDER BY t.id DESC LIMIT ?",
            args + [max_export_rows + 1],
        ).fetchall()
        if len(rows) > max_export_rows:
            raise HTTPException(
                413,
                f"L'export dépasse {max_export_rows} lignes; limitez la période ou les filtres.",
            )
    finally:
        con.close()

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(["Référence", "Date", "Type", "Compte source", "Compte destination", "Montant", "Devise", "Statut", "Description"])
    for row in rows:
        amount = (Decimal(int(row["amount_cents"])) / Decimal(100)).quantize(Decimal("0.01"))
        writer.writerow([
            _csv_safe_cell(row["reference"]), _csv_safe_cell(row["created_at"]),
            _csv_safe_cell(row["transaction_type"]), _csv_safe_cell(row["source_number"]),
            _csv_safe_cell(row["destination_number"]), format(amount, ".2f"), _csv_safe_cell(row["currency"]),
            _csv_safe_cell(row["status"]), _csv_safe_cell(row["description"]),
        ])

    filename = f"bankservices-transactions-{datetime.now().strftime('%Y%m%d')}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )

@app.get("/api/ledger/{account_id}")
def account_ledger(account_id: int, user=Depends(current_user)):
    con=connect()
    account=con.execute("SELECT id,client_id,account_number,branch_id FROM accounts WHERE id=?",(account_id,)).fetchone()
    if not account:
        con.close(); raise HTTPException(404,"Compte introuvable")
    if user['role']=='CUSTOMER' and account['client_id'] != user['client_id']:
        con.close(); raise HTTPException(403,"Accès interdit à ce compte")
    if user['role'] not in ('ADMIN','CUSTOMER') and account['branch_id'] != user.get('branch_id'):
        con.close(); raise HTTPException(403,"Compte d'une autre agence")
    rows=con.execute("SELECT le.*,t.reference,t.transaction_type,t.created_at transaction_date FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id WHERE le.account_id=? ORDER BY le.id DESC LIMIT 500",(account_id,)).fetchall()
    con.close()
    return {"account_number":account['account_number'],"entries":[dict(r,amount=r['amount_cents']/100) for r in rows]}

@app.get("/api/accounts/{account_id}/statement")
def account_statement(
    account_id: int,
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    limit: int = 200,
    offset: int = 0,
    user=Depends(current_user),
):
    """Return a bounded, paginated statement with a correct page opening balance."""
    if not 1 <= limit <= 500 or offset < 0:
        raise HTTPException(400, "limit doit être entre 1 et 500 et offset doit être positif")
    con = connect()
    try:
        account = con.execute(
            "SELECT id,client_id,account_number,account_type,currency,balance_cents,branch_id "
            "FROM accounts WHERE id=?", (account_id,),
        ).fetchone()
        if not account:
            raise HTTPException(404, "Compte introuvable")
        if user['role'] == 'CUSTOMER' and account['client_id'] != user['client_id']:
            raise HTTPException(403, "Accès interdit à ce compte")
        if user['role'] not in ('ADMIN', 'CUSTOMER') and account['branch_id'] != user.get('branch_id'):
            raise HTTPException(403, "Compte d'une autre agence")

        for label, value in (("date_from", date_from), ("date_to", date_to)):
            if value:
                try:
                    datetime.strptime(value, "%Y-%m-%d")
                except ValueError as exc:
                    raise HTTPException(400, f"{label} doit respecter YYYY-MM-DD") from exc
        if date_from and date_to and date_from > date_to:
            raise HTTPException(400, "date_from doit être antérieure ou égale à date_to")

        date_expr = date_expression("t.created_at")
        date_parameter = "CAST(? AS DATE)" if DB_BACKEND == "postgresql" else "?"
        conditions = ["le.account_id=?"]
        filter_args = [account_id]
        if date_from:
            conditions.append(f"{date_expr} >= {date_parameter}")
            filter_args.append(date_from)
        if date_to:
            conditions.append(f"{date_expr} <= {date_parameter}")
            filter_args.append(date_to)
        where = " AND ".join(conditions)

        total = con.execute(
            "SELECT COUNT(*) FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id WHERE " + where,
            filter_args,
        ).fetchone()[0]
        # The page opening balance includes all movements before date_from, plus
        # all matching statement rows skipped by OFFSET. This avoids the old
        # 2,000-row truncation that could silently report an incorrect balance.
        if date_from:
            opening_expr = date_expression("t.created_at")
            opening_row = con.execute(
                "SELECT COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE -le.amount_cents END),0) "
                "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id "
                f"WHERE le.account_id=? AND {opening_expr} < ?",
                (account_id, date_from),
            ).fetchone()
            balance = int(opening_row[0] or 0)
        else:
            balance = 0

        if offset:
            prior_rows = con.execute(
                "SELECT le.entry_side,le.amount_cents FROM ledger_entries le "
                "JOIN transactions t ON t.id=le.transaction_id WHERE " + where +
                " ORDER BY le.id ASC LIMIT ?",
                filter_args + [offset],
            ).fetchall()
            balance += sum(
                int(row['amount_cents']) if row['entry_side'] == 'CREDIT' else -int(row['amount_cents'])
                for row in prior_rows
            )

        opening_balance = balance
        rows = con.execute(
            "SELECT le.id,le.entry_side,le.amount_cents,t.reference,t.transaction_type,t.description,t.created_at "
            "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id WHERE " + where +
            " ORDER BY le.id ASC LIMIT ? OFFSET ?",
            filter_args + [limit, offset],
        ).fetchall()
        entries = []
        for row in rows:
            credit = int(row['amount_cents']) if row['entry_side'] == 'CREDIT' else 0
            debit = int(row['amount_cents']) if row['entry_side'] == 'DEBIT' else 0
            balance += credit - debit
            entries.append({
                "reference": row['reference'], "type": row['transaction_type'],
                "description": row['description'], "date": row['created_at'],
                "debit": debit / 100, "credit": credit / 100, "balance": balance / 100,
            })
        return {
            "account_number": account['account_number'], "account_type": account['account_type'],
            "currency": account['currency'], "opening_balance": opening_balance / 100,
            "closing_balance": balance / 100, "entries": entries,
            "total": int(total), "limit": limit, "offset": offset,
            "has_more": offset + len(entries) < total,
        }
    finally:
        con.close()


MAX_ACCOUNT_STATEMENT_EXPORT_ROWS = 10000


@app.get("/api/accounts/{account_id}/statement/export.csv")
def export_account_statement_csv(
    account_id: int,
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    user=Depends(current_user),
):
    """Export a complete, access-scoped account statement with safe CSV cells.

    A repeatable-read snapshot on PostgreSQL (and a read transaction on SQLite)
    keeps the opening balance and exported ledger rows internally consistent.
    """
    for label, value in (("date_from", date_from), ("date_to", date_to)):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError as exc:
                raise HTTPException(400, f"{label} doit respecter YYYY-MM-DD") from exc
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "date_from doit être antérieure ou égale à date_to")

    con = connect()
    try:
        con.execute("BEGIN ISOLATION LEVEL REPEATABLE READ" if DB_BACKEND == "postgresql" else "BEGIN")
        account = con.execute(
            "SELECT id,client_id,account_number,account_type,currency,branch_id "
            "FROM accounts WHERE id=?", (account_id,),
        ).fetchone()
        if not account:
            raise HTTPException(404, "Compte introuvable")
        if user["role"] == "CUSTOMER" and account["client_id"] != user["client_id"]:
            raise HTTPException(403, "Accès interdit à ce compte")
        if user["role"] not in ("ADMIN", "CUSTOMER") and account["branch_id"] != user.get("branch_id"):
            raise HTTPException(403, "Compte d'une autre agence")

        date_expr = date_expression("t.created_at")
        date_parameter = "CAST(? AS DATE)" if DB_BACKEND == "postgresql" else "?"
        conditions = ["le.account_id=?"]
        args = [account_id]
        if date_from:
            conditions.append(f"{date_expr} >= {date_parameter}")
            args.append(date_from)
        if date_to:
            conditions.append(f"{date_expr} <= {date_parameter}")
            args.append(date_to)
        where = " AND ".join(conditions)
        rows = con.execute(
            "SELECT le.entry_side,le.amount_cents,t.reference,t.transaction_type,t.description,t.created_at "
            "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id WHERE " + where +
            " ORDER BY le.id ASC LIMIT ?",
            args + [MAX_ACCOUNT_STATEMENT_EXPORT_ROWS + 1],
        ).fetchall()
        if len(rows) > MAX_ACCOUNT_STATEMENT_EXPORT_ROWS:
            raise HTTPException(
                413,
                f"Le relevé dépasse {MAX_ACCOUNT_STATEMENT_EXPORT_ROWS} mouvements; réduisez la période.",
            )

        opening_cents = 0
        if date_from:
            opening = con.execute(
                "SELECT COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE -le.amount_cents END),0) "
                "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id "
                f"WHERE le.account_id=? AND {date_expr} < {date_parameter}",
                (account_id, date_from),
            ).fetchone()
            opening_cents = int(opening[0] or 0)

        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow(["Compte", _csv_safe_cell(account["account_number"])])
        writer.writerow(["Type de compte", _csv_safe_cell(account["account_type"])])
        writer.writerow(["Devise", _csv_safe_cell(account["currency"])])
        writer.writerow(["Date début", date_from or "Toutes les dates"])
        writer.writerow(["Date fin", date_to or "Toutes les dates"])
        writer.writerow([f"Solde d'ouverture ({account['currency']})", format(Decimal(opening_cents) / Decimal(100), ".2f")])
        writer.writerow([])
        writer.writerow(["Date", "Référence", "Type", "Description", f"Débit ({account['currency']})", f"Crédit ({account['currency']})", f"Solde ({account['currency']})"])
        balance_cents = opening_cents
        for row in rows:
            amount_cents = int(row["amount_cents"])
            debit_cents = amount_cents if row["entry_side"] == "DEBIT" else 0
            credit_cents = amount_cents if row["entry_side"] == "CREDIT" else 0
            balance_cents += credit_cents - debit_cents
            writer.writerow([
                _csv_safe_cell(row["created_at"]),
                _csv_safe_cell(row["reference"]),
                _csv_safe_cell(row["transaction_type"]),
                _csv_safe_cell(row["description"]),
                format(Decimal(debit_cents) / Decimal(100), ".2f"),
                format(Decimal(credit_cents) / Decimal(100), ".2f"),
                format(Decimal(balance_cents) / Decimal(100), ".2f"),
            ])
        writer.writerow([])
        writer.writerow([f"Solde de clôture ({account['currency']})", format(Decimal(balance_cents) / Decimal(100), ".2f")])
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    filename = f"bankservices-account-statement-{account_id}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@app.get("/api/accounts/{account_id}/statement/export.json")
def export_account_statement_json(
    account_id: int,
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    user=Depends(current_user),
):
    """Return one authorization-scoped, repeatable-read statement snapshot for PDF clients."""
    for label, value in (("date_from", date_from), ("date_to", date_to)):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError as exc:
                raise HTTPException(400, f"{label} doit respecter YYYY-MM-DD") from exc
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "date_from doit être antérieure ou égale à date_to")

    con = connect()
    try:
        con.execute("BEGIN ISOLATION LEVEL REPEATABLE READ" if DB_BACKEND == "postgresql" else "BEGIN")
        account = con.execute(
            "SELECT id,client_id,account_number,account_type,currency,branch_id "
            "FROM accounts WHERE id=?", (account_id,),
        ).fetchone()
        if not account:
            raise HTTPException(404, "Compte introuvable")
        if user["role"] == "CUSTOMER" and account["client_id"] != user["client_id"]:
            raise HTTPException(403, "Accès interdit à ce compte")
        if user["role"] not in ("ADMIN", "CUSTOMER") and account["branch_id"] != user.get("branch_id"):
            raise HTTPException(403, "Compte d'une autre agence")

        date_expr = date_expression("t.created_at")
        date_parameter = "CAST(? AS DATE)" if DB_BACKEND == "postgresql" else "?"
        conditions = ["le.account_id=?"]
        args = [account_id]
        if date_from:
            conditions.append(f"{date_expr} >= {date_parameter}")
            args.append(date_from)
        if date_to:
            conditions.append(f"{date_expr} <= {date_parameter}")
            args.append(date_to)
        where = " AND ".join(conditions)
        rows = con.execute(
            "SELECT le.entry_side,le.amount_cents,t.reference,t.transaction_type,t.description,t.created_at "
            "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id WHERE " + where +
            " ORDER BY le.id ASC LIMIT ?",
            args + [MAX_ACCOUNT_STATEMENT_EXPORT_ROWS + 1],
        ).fetchall()
        if len(rows) > MAX_ACCOUNT_STATEMENT_EXPORT_ROWS:
            raise HTTPException(
                413,
                f"Le relevé dépasse {MAX_ACCOUNT_STATEMENT_EXPORT_ROWS} mouvements; réduisez la période.",
            )

        opening_cents = 0
        if date_from:
            opening = con.execute(
                "SELECT COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE -le.amount_cents END),0) "
                "FROM ledger_entries le JOIN transactions t ON t.id=le.transaction_id "
                f"WHERE le.account_id=? AND {date_expr} < {date_parameter}",
                (account_id, date_from),
            ).fetchone()
            opening_cents = int(opening[0] or 0)

        balance_cents = opening_cents
        entries = []
        for row in rows:
            amount_cents = int(row["amount_cents"])
            debit_cents = amount_cents if row["entry_side"] == "DEBIT" else 0
            credit_cents = amount_cents if row["entry_side"] == "CREDIT" else 0
            balance_cents += credit_cents - debit_cents
            entries.append({
                "date": row["created_at"], "reference": row["reference"],
                "type": row["transaction_type"], "description": row["description"],
                "debit": float(Decimal(debit_cents) / Decimal(100)),
                "credit": float(Decimal(credit_cents) / Decimal(100)),
                "balance": float(Decimal(balance_cents) / Decimal(100)),
            })
        payload = {
            "account_number": account["account_number"], "account_type": account["account_type"],
            "currency": account["currency"], "date_from": date_from, "date_to": date_to,
            "opening_balance": float(Decimal(opening_cents) / Decimal(100)),
            "closing_balance": float(Decimal(balance_cents) / Decimal(100)),
            "total": len(entries), "entries": entries,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def validate_period(period: str) -> str:
    try:
        datetime.strptime(period, "%Y-%m")
        return period
    except ValueError:
        raise HTTPException(400, "La période doit respecter YYYY-MM")

def cents_from_decimal(value: Decimal) -> int:
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

@app.post("/api/interest/accrue")
def accrue_monthly_interest(period: str, user=Depends(require_roles('ADMIN','MANAGER'))):
    """Accrue configured monthly interest; custom currencies are opt-in per currency."""
    period = validate_period(period)
    default_rate_bps = int(os.getenv("BANK_ANNUAL_INTEREST_BPS", "200"))
    if default_rate_bps < 0 or default_rate_bps > 5000:
        raise HTTPException(500, "Taux annuel configuré hors limites")
    processed, skipped = 0, 0
    totals_by_currency: dict[str, int] = {}
    processed_by_currency: dict[str, int] = {}
    skipped_unconfigured: dict[str, int] = {}
    with transaction() as con:
        catalog = con.execute("SELECT code FROM currencies WHERE active=1 ORDER BY code").fetchall()
        for item in catalog:
            totals_by_currency[item['code']] = 0
            processed_by_currency[item['code']] = 0
        sql="SELECT * FROM accounts WHERE account_type='EPARGNE' AND status='ACTIVE'"; args=[]
        if user['role']!='ADMIN': sql += " AND branch_id=?"; args=[user.get('branch_id')]
        accounts = con.execute(sql+" ORDER BY id" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""),args).fetchall()
        for account in accounts:
            code = account['currency']
            configured = os.getenv(f"BANK_{code}_ANNUAL_INTEREST_BPS")
            if configured is None and code not in ('DZD', 'EUR'):
                skipped += 1
                skipped_unconfigured[code] = skipped_unconfigured.get(code, 0) + 1
                continue
            annual_rate_bps = int(configured if configured is not None else default_rate_bps)
            if annual_rate_bps < 0 or annual_rate_bps > 5000:
                raise HTTPException(500, f"Taux annuel configuré hors limites pour {code}")
            key = f"INTEREST:{account['id']}:{period}"
            if con.execute("SELECT 1 FROM transactions WHERE idempotency_key=?", (key,)).fetchone():
                skipped += 1; continue
            amount = cents_from_decimal(Decimal(account['balance_cents']) * Decimal(annual_rate_bps) / Decimal(10000 * 12))
            if amount <= 0:
                skipped += 1; continue
            ref = 'IN-' + uuid.uuid4().hex[:12].upper()
            cur = con.execute("INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?)", (ref,'INTEREST',account['id'],amount,'COMPLETED',f"Intérêts mensuels {period} ({annual_rate_bps/100:.2f}% annuel)",key,hashlib.sha256(key.encode()).hexdigest(),user['id']))
            con.execute("UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 WHERE id=?", (amount,account['id']))
            post_ledger(con,cur.lastrowid,[(None,'INTEREST_EXPENSE','DEBIT',amount),(account['id'],'CUSTOMER_LIABILITY','CREDIT',amount)])
            audit(con,user['id'],'INTEREST_ACCRUED','TRANSACTION',cur.lastrowid,period)
            notify_client_users(con, account['client_id'], 'INTEREST', 'Intérêts crédités', f'Intérêts de {amount/100:.2f} {code} crédités au compte {account["account_number"]} pour {period}.', 'TRANSACTION', cur.lastrowid)
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user['id'], 'INTEREST_BATCH_POSTED', 'INFO', f'reference={ref};period={period};amount_cents={amount};currency={code}'))
            processed += 1; totals_by_currency.setdefault(code, 0); processed_by_currency.setdefault(code, 0)
            totals_by_currency[code] += amount; processed_by_currency[code] += 1
    totals = {code: value/100 for code, value in totals_by_currency.items()}
    return {"period":period,"processed_accounts":processed,"processed_by_currency":processed_by_currency,
            "skipped_accounts":skipped,"skipped_unconfigured_currencies":skipped_unconfigured,
            "totals_by_currency":totals,"total_interest":totals.get('DZD',0.0)}

@app.post("/api/fees/collect")
def collect_monthly_fees(period: str, user=Depends(require_roles('ADMIN','MANAGER'))):
    """Collect configured monthly fees; new currencies require an explicit fee policy."""
    period = validate_period(period)
    default_fee_cents = int(os.getenv("BANK_CURRENT_ACCOUNT_MONTHLY_FEE_CENTS", "5000"))
    if default_fee_cents < 0 or default_fee_cents > 1000000:
        raise HTTPException(500, "Frais mensuels configurés hors limites")
    processed, skipped = 0, 0
    totals_by_currency: dict[str, int] = {}
    processed_by_currency: dict[str, int] = {}
    fee_by_currency: dict[str, int] = {}
    skipped_unconfigured: dict[str, int] = {}
    with transaction() as con:
        catalog = con.execute("SELECT code FROM currencies WHERE active=1 ORDER BY code").fetchall()
        for item in catalog:
            totals_by_currency[item['code']] = 0
            processed_by_currency[item['code']] = 0
            fee_by_currency[item['code']] = 0
        sql="SELECT * FROM accounts WHERE account_type='COURANT' AND status='ACTIVE'"; args=[]
        if user['role']!='ADMIN': sql += " AND branch_id=?"; args=[user.get('branch_id')]
        accounts = con.execute(sql+" ORDER BY id" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""),args).fetchall()
        for account in accounts:
            code = account['currency']
            configured = os.getenv(f"BANK_{code}_CURRENT_ACCOUNT_MONTHLY_FEE_CENTS")
            if configured is None and code not in ('DZD', 'EUR'):
                skipped += 1
                skipped_unconfigured[code] = skipped_unconfigured.get(code, 0) + 1
                continue
            configured_default = str(default_fee_cents) if code == 'DZD' else ('0' if code == 'EUR' else configured)
            fee_cents = int(configured if configured is not None else configured_default)
            if fee_cents < 0 or fee_cents > 1000000:
                raise HTTPException(500, f"Frais mensuels configurés hors limites pour {code}")
            key = f"FEE:{account['id']}:{period}"
            if con.execute("SELECT 1 FROM transactions WHERE idempotency_key=?", (key,)).fetchone():
                skipped += 1; continue
            if fee_cents == 0 or account['balance_cents'] < fee_cents:
                skipped += 1; continue
            ref = 'FE-' + uuid.uuid4().hex[:12].upper()
            cur = con.execute("INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?)", (ref,'FEE',account['id'],fee_cents,'COMPLETED',f"Frais de tenue de compte {period}",key,hashlib.sha256(key.encode()).hexdigest(),user['id']))
            con.execute("UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 WHERE id=?", (fee_cents,account['id']))
            post_ledger(con,cur.lastrowid,[(account['id'],'CUSTOMER_LIABILITY','DEBIT',fee_cents),(None,'FEE_REVENUE','CREDIT',fee_cents)])
            audit(con,user['id'],'MONTHLY_FEE_COLLECTED','TRANSACTION',cur.lastrowid,period)
            notify_client_users(con, account['client_id'], 'FEE', 'Frais mensuels prélevés', f'Frais de tenue de compte de {fee_cents/100:.2f} {code} prélevés sur {account["account_number"]} pour {period}.', 'TRANSACTION', cur.lastrowid)
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user['id'], 'MONTHLY_FEE_COLLECTED', 'INFO', f'reference={ref};period={period};amount_cents={fee_cents};currency={code}'))
            processed += 1; totals_by_currency.setdefault(code, 0); processed_by_currency.setdefault(code, 0); fee_by_currency.setdefault(code, 0)
            totals_by_currency[code] += fee_cents; processed_by_currency[code] += 1; fee_by_currency[code] = fee_cents
    totals = {code: value/100 for code, value in totals_by_currency.items()}
    fee_per_account = {code: value/100 for code, value in fee_by_currency.items()}
    return {"period":period,"fee_per_account":fee_per_account.get('DZD',0.0),
            "fee_per_account_by_currency":fee_per_account,"processed_accounts":processed,
            "processed_by_currency":processed_by_currency,"skipped_accounts":skipped,
            "skipped_unconfigured_currencies":skipped_unconfigured,"totals_by_currency":totals,
            "total_fees":totals.get('DZD',0.0)}


@app.get("/api/search")
def global_search(q: str = Query(min_length=2, max_length=80), user=Depends(current_user)):
    """Role- and branch-scoped quick search; returns display-safe summaries only."""
    term = q.strip()
    if len(term) < 2:
        return {"items": []}
    pattern = f"%{term.lower()}%"
    items = []
    with managed_connection() as con:
        if user["role"] == "CUSTOMER":
            # Customers can search only accounts and operations belonging to their own client record.
            if not user.get("client_id"):
                return {"items": []}
            rows = con.execute(
                "SELECT a.id,a.account_number,a.account_type,a.currency,a.status,c.first_name,c.last_name "
                "FROM accounts a JOIN clients c ON c.id=a.client_id "
                "WHERE a.client_id=? AND (lower(a.account_number) LIKE ? OR lower(c.first_name) LIKE ? OR lower(c.last_name) LIKE ?) "
                "ORDER BY a.id DESC LIMIT 4",
                (user["client_id"], pattern, pattern, pattern),
            ).fetchall()
            items.extend({"kind":"account","id":r["id"],"title":r["account_number"],"subtitle":f"{r['account_type']} · {r['currency']} · {r['status']}","path":"/accounts"} for r in rows)
            rows = con.execute(
                "SELECT t.id,t.reference,t.transaction_type,t.amount_cents,t.status,t.created_at,a.currency "
                "FROM transactions t LEFT JOIN accounts a ON a.id=COALESCE(t.source_account_id,t.destination_account_id) "
                "WHERE (t.source_account_id IN (SELECT id FROM accounts WHERE client_id=?) OR "
                "t.destination_account_id IN (SELECT id FROM accounts WHERE client_id=?)) "
                "AND (lower(t.reference) LIKE ? OR lower(t.description) LIKE ?) ORDER BY t.id DESC LIMIT 4",
                (user["client_id"], user["client_id"], pattern, pattern),
            ).fetchall()
            items.extend({"kind":"transaction","id":r["id"],"title":r["reference"],"subtitle":f"{r['transaction_type']} · {r['amount_cents']/100:,.2f} {r['currency'] or ''} · {r['status']}","path":"/transactions"} for r in rows)
        else:
            branch_clause = "" if user["role"] == "ADMIN" else " AND c.branch_id=?"
            rows = con.execute(
                "SELECT c.id,c.customer_number,c.first_name,c.last_name,c.email,c.phone,c.status "
                "FROM clients c WHERE (lower(c.customer_number) LIKE ? OR lower(c.first_name) LIKE ? OR lower(c.last_name) LIKE ? OR lower(c.email) LIKE ? OR lower(c.phone) LIKE ?)" + branch_clause + " ORDER BY c.id DESC LIMIT 4",
                ((pattern, pattern, pattern, pattern, pattern) if user["role"] == "ADMIN" else (pattern, pattern, pattern, pattern, pattern, user.get("branch_id"))),
            ).fetchall()
            items.extend({"kind":"client","id":r["id"],"title":f"{r['first_name']} {r['last_name']}","subtitle":f"{r['customer_number']} · {r['email']} · {r['status']}","path":"/clients"} for r in rows)
            account_branch = "" if user["role"] == "ADMIN" else " AND a.branch_id=?"
            rows = con.execute(
                "SELECT a.id,a.account_number,a.currency,a.status,c.first_name,c.last_name,c.customer_number,c.email,c.phone "
                "FROM accounts a JOIN clients c ON c.id=a.client_id "
                "WHERE (lower(a.account_number) LIKE ? OR lower(c.customer_number) LIKE ? OR lower(c.first_name) LIKE ? OR lower(c.last_name) LIKE ? OR lower(c.email) LIKE ? OR lower(c.phone) LIKE ?)" + account_branch + " ORDER BY a.id DESC LIMIT 4",
                ((pattern,) * 6 if user["role"] == "ADMIN" else (pattern, pattern, pattern, pattern, pattern, pattern, user.get("branch_id"))),
            ).fetchall()
            items.extend({"kind":"account","id":r["id"],"title":r["account_number"],"subtitle":f"{r['first_name']} {r['last_name']} · {r['currency']} · {r['status']}","path":"/accounts"} for r in rows)
            tx_branch = "" if user["role"] == "ADMIN" else " AND (s.branch_id=? OR d.branch_id=?)"
            txargs = (pattern, pattern, pattern) if user["role"] == "ADMIN" else (pattern, pattern, pattern, user.get("branch_id"), user.get("branch_id"))
            rows = con.execute(
                "SELECT t.id,t.reference,t.transaction_type,t.amount_cents,t.status,t.created_at,COALESCE(s.currency,d.currency) currency "
                "FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id "
                "WHERE (lower(t.reference) LIKE ? OR lower(t.description) LIKE ? OR CAST(t.id AS TEXT) LIKE ?)" + tx_branch + " ORDER BY t.id DESC LIMIT 4",
                txargs,
            ).fetchall()
            items.extend({"kind":"transaction","id":r["id"],"title":r["reference"],"subtitle":f"{r['transaction_type']} · {r['amount_cents']/100:,.2f} {r['currency'] or ''} · {r['status']}","path":"/transactions"} for r in rows)

        # Additional administrative navigation targets. These summaries expose
        # no credentials, balances or private authentication metadata.
        if user["role"] == "ADMIN":
            rows = con.execute(
                "SELECT id,code,name,address,active FROM branches "
                "WHERE lower(code || ' ' || name || ' ' || COALESCE(address,'')) LIKE ? "
                "ORDER BY active DESC,name LIMIT 3",
                (pattern.lower(),),
            ).fetchall()
            items.extend({"kind":"branch","id":r["id"],"title":r["name"],"subtitle":f"{r['code']} · {'ACTIVE' if r['active'] else 'INACTIVE'}","path":"/branches"} for r in rows)
            rows = con.execute(
                "SELECT u.id,u.username,u.role,u.active,b.name branch_name FROM users u "
                "LEFT JOIN branches b ON b.id=u.branch_id WHERE u.role IN ('ADMIN','MANAGER','TELLER') "
                "AND lower(u.username || ' ' || u.role || ' ' || COALESCE(b.name,'')) LIKE ? "
                "ORDER BY u.id DESC LIMIT 3",
                (pattern.lower(),),
            ).fetchall()
            items.extend({"kind":"staff","id":r["id"],"title":r["username"],"subtitle":f"{r['role']} · {r['branch_name'] or '—'} · {'ACTIVE' if r['active'] else 'INACTIVE'}","path":"/branches"} for r in rows)

        # Advantage searches remain inside the caller's existing role/branch
        # boundary and lead to the single financing workspace.
        rows = con.execute(
            "SELECT o.id,o.offer_code,o.title,o.product_name,m.legal_name merchant_name "
            "FROM advantage_offers o JOIN advantage_merchants m ON m.id=o.merchant_id "
            "WHERE lower(o.offer_code || ' ' || o.title || ' ' || o.product_name || ' ' || m.legal_name) LIKE ? "
            "AND o.status IN ('DRAFT','PUBLISHED','PAUSED') ORDER BY o.id DESC LIMIT 3",
            (pattern.lower(),),
        ).fetchall() if user["role"] != "CUSTOMER" else con.execute(
            "SELECT o.id,o.offer_code,o.title,o.product_name,m.legal_name merchant_name "
            "FROM advantage_offers o JOIN advantage_merchants m ON m.id=o.merchant_id "
            "WHERE o.status='PUBLISHED' AND m.status='ACTIVE' "
            "AND lower(o.offer_code || ' ' || o.title || ' ' || o.product_name || ' ' || m.legal_name) LIKE ? "
            "ORDER BY o.id DESC LIMIT 3", (pattern.lower(),)
        ).fetchall()
        items.extend({"kind":"offer","id":r["id"],"title":r["title"],"subtitle":f"{r['offer_code']} · {r['merchant_name']} · {r['product_name']}","path":"/advantage"} for r in rows)

        if user["role"] == "CUSTOMER" and user.get("client_id"):
            rows = con.execute(
                "SELECT c.id,c.contract_number,c.servicing_status,"
                "COALESCE(SUM(i.amount_cents-i.paid_cents),0) outstanding_cents "
                "FROM advantage_contracts c LEFT JOIN advantage_installments i ON i.contract_id=c.id "
                "WHERE c.client_id=? AND lower(c.contract_number) LIKE ? "
                "GROUP BY c.id,c.contract_number,c.servicing_status ORDER BY c.id DESC LIMIT 4",
                (user["client_id"], pattern.lower()),
            ).fetchall()
            items.extend({"kind":"contract","id":r["id"],"title":r["contract_number"],"subtitle":f"{r['servicing_status']} · {r['outstanding_cents']/100:,.2f} DZD","path":"/advantage"} for r in rows)
        elif user["role"] in ("ADMIN", "MANAGER"):
            contract_sql = ("SELECT a.id,a.contract_number,a.servicing_status,c.customer_number,c.first_name,c.last_name "
                            "FROM advantage_contracts a JOIN clients c ON c.id=a.client_id "
                            "WHERE lower(a.contract_number || ' ' || c.customer_number || ' ' || c.first_name || ' ' || c.last_name) LIKE ?")
            contract_args: tuple[Any, ...] = (pattern.lower(),)
            if user["role"] != "ADMIN":
                contract_sql += " AND c.branch_id=?"
                contract_args = (pattern.lower(), user.get("branch_id"))
            rows = con.execute(contract_sql + " ORDER BY a.id DESC LIMIT 4", contract_args).fetchall()
            items.extend({"kind":"contract","id":r["id"],"title":r["contract_number"],"subtitle":f"{r['customer_number']} · {r['first_name']} {r['last_name']} · {r['servicing_status']}","path":"/advantage"} for r in rows)
    return {"items": items[:25]}


@app.get("/{full_path:path}")
def react_spa_fallback(full_path: str):
    """Serve Vite public files and fall back to the React SPA for client routes."""
    if full_path == "static" or full_path.startswith("static/"):
        raise HTTPException(404, "Ressource introuvable")

    react_root = REACT_DIST.resolve()
    react_index = react_root / "index.html"

    # Vite copies files from frontend/public (for example the SEREVA logo and
    # favicon) to the build root, not to /assets. Serve only files contained in
    # that build directory; never allow traversal or directory listing.
    if full_path:
        requested_path = Path(full_path)
        if any(part.startswith(".") for part in requested_path.parts):
            raise HTTPException(404, "Ressource introuvable")
        requested_file = (react_root / requested_path).resolve()
        try:
            requested_file.relative_to(react_root)
        except ValueError:
            raise HTTPException(404, "Ressource introuvable")
        if requested_file.is_file() and requested_file != react_index:
            return FileResponse(
                requested_file,
                headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"},
            )
        # A missing file-like URL is an asset 404, not an HTML SPA response.
        if requested_path.suffix:
            raise HTTPException(404, "Ressource introuvable")

    if not react_index.is_file():
        raise HTTPException(503, "React interface not built. Run the Windows launcher or build frontend/.")
    return FileResponse(react_index, headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})

