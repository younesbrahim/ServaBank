"""PostgreSQL-first persistence with a SQLite compatibility backend for legacy tests."""
import sqlite3
import os
import re
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_BACKEND = "postgresql" if DATABASE_URL.startswith(("postgresql://", "postgres://")) else "sqlite"


def _validate_database_tls(connection_url: str, *, required: bool) -> None:
    """Require certificate- and hostname-verified TLS for internet deployments."""
    if not required:
        return
    if not connection_url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("Cloud deployment requires a PostgreSQL DATABASE_URL")
    try:
        query = parse_qs(urlsplit(connection_url).query, keep_blank_values=True)
    except ValueError as exc:
        raise RuntimeError("Cloud DATABASE_URL is malformed") from exc
    sslmode = (query.get("sslmode") or [""])[-1].strip().lower()
    if sslmode != "verify-full":
        raise RuntimeError(
            "Cloud database connections require sslmode=verify-full; "
            "configure the managed database CA trust before startup"
        )


_require_database_tls = os.getenv("BANK_REQUIRE_DATABASE_TLS", "false").strip().lower() in {
    "1", "true", "yes", "on"
}
_validate_database_tls(DATABASE_URL, required=_require_database_tls)

class HybridRow(dict):
    """Mapping row with sqlite3.Row-compatible integer indexing."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)

class PgCursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount
    def fetchone(self): return self._cursor.fetchone()
    def fetchall(self): return self._cursor.fetchall()
    def __iter__(self): return iter(self._cursor)

def _hybrid_row_factory(cursor):
    """Return hybrid mapping rows for queries, and tuples for no-result SQL.

    Psycopg invokes the configured row factory when a statement is executed.
    DDL/transaction statements (for example CREATE TABLE or advisory locks)
    have no cursor.description. They still need a valid row-maker even though
    no rows will be fetched. Treating description=None as an iterable caused
    application startup to fail on the first CREATE TABLE migration statement.
    """
    description = cursor.description
    if description is None:
        return lambda values: tuple(values)
    names = [column.name for column in description]
    return lambda values: HybridRow(zip(names, values))

@lru_cache(maxsize=1)
def _integrity_error_type():
    """Resolve Psycopg's integrity exception once, with a test fallback."""
    try:
        from psycopg import IntegrityError
        return IntegrityError
    except ImportError:
        return sqlite3.IntegrityError


class PgConnection:
    """DB-API compatibility wrapper that returns pooled connections on close."""
    def __init__(self, raw, release_context=None):
        self.raw = raw
        self._release_context = release_context
        self._closed = False
    @staticmethod
    def _sql(sql, *, add_returning_id=True):
        sql = sql.strip()
        sql = re.sub(r"^INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
        if add_returning_id and re.match(r"^INSERT INTO", sql, flags=re.I) and "ON CONFLICT" not in sql.upper():
            table = re.match(r"^INSERT INTO\s+([a-zA-Z_][\w]*)", sql, flags=re.I)
            # These tables use a natural/composite primary key rather than an
            # `id` identity column. Appending RETURNING id breaks PostgreSQL
            # inserts in demo seeding and other callers that do not need a row id.
            no_identity_tables = {"login_attempts", "customer_financial_profiles"}
            if table and table.group(1).lower() not in no_identity_tables and "RETURNING" not in sql.upper():
                sql += " RETURNING id"
        sql = sql.replace("?", "%s")
        if re.match(r"^(INSERT|UPDATE)", sql, flags=re.I) and "CURRENT_TIMESTAMP" in sql.upper():
            sql = re.sub(r"CURRENT_TIMESTAMP\b", "CURRENT_TIMESTAMP::text", sql, flags=re.I)
        return sql
    def execute(self, sql, params=None):
        """Execute SQL without enabling Psycopg placeholder parsing unnecessarily.

        Psycopg treats percent signs as placeholders whenever a parameter
        sequence is supplied, even when that sequence is empty. PostgreSQL
        PL/pgSQL bodies legitimately contain percent markers in RAISE EXCEPTION
        format strings (for example ``... transaction %``). Passing the default
        empty tuple therefore made Psycopg reject valid DDL with
        ``only '%s', '%b', '%t' are allowed as placeholders``.

        Send parameterless statements with the one-argument execute() form.
        Real qmark parameters are still translated to Psycopg's ``%s`` form and
        passed unchanged when a non-empty parameter collection is present.
        """
        integrity_error = _integrity_error_type()
        query = self._sql(sql)
        try:
            no_parameters = params is None or (
                isinstance(params, (tuple, list, dict)) and len(params) == 0
            )
            cur = self.raw.execute(query) if no_parameters else self.raw.execute(query, params)
            last_id = None
            if "RETURNING ID" in query.upper():
                row = cur.fetchone()
                if row: last_id = row["id"]
            return PgCursor(cur, last_id)
        except integrity_error as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
    def executemany(self, sql, seq):
        """Execute a batch and wrap the cursor, not executemany()'s return value.

        Psycopg 3's Cursor.executemany() mutates the cursor and returns None.
        Keeping the cursor also preserves rowcount for callers. Batch INSERTs
        must not receive the compatibility RETURNING id clause: callers do not
        consume a single generated ID from a multi-row execution.
        """
        integrity_error = _integrity_error_type()
        cursor = self.raw.cursor()
        try:
            cursor.executemany(self._sql(sql, add_returning_id=False), seq)
            return PgCursor(cursor)
        except integrity_error as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
    @property
    def in_transaction(self):
        """Whether the wrapped psycopg connection currently has an open transaction."""
        try:
            return self.raw.info.transaction_status.name != "IDLE"
        except Exception:
            return False
    def commit(self): self.raw.execute("COMMIT")
    def rollback(self):
        try:
            self.raw.execute("ROLLBACK")
        except Exception:
            pass
    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._release_context is not None:
            # Psycopg's pool context returns the connection to the pool.
            self._release_context.__exit__(None, None, None)
        else:
            self.raw.close()
        active = _request_connections.get()
        if active is not None:
            active.discard(self)


DB_PATH = Path(os.getenv("BANKSERVICES_DB_PATH", str(Path(__file__).resolve().parent.parent / "bankservices.db")))

def date_expression(column: str) -> str:
    """Return a date-only SQL expression compatible with the active backend."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?", column):
        raise ValueError("Unsafe SQL column expression")
    return f"CAST({column} AS DATE)" if DB_BACKEND == "postgresql" else f"date({column})"
SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS branches (
 id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
 address TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('ADMIN','MANAGER','TELLER','CUSTOMER')),
 client_id INTEGER, active INTEGER NOT NULL DEFAULT 1, branch_id INTEGER REFERENCES branches(id),
 mfa_enabled INTEGER NOT NULL DEFAULT 0, mfa_secret TEXT, mfa_pending_secret TEXT, mfa_last_step INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clients (
 id INTEGER PRIMARY KEY, customer_number TEXT UNIQUE NOT NULL,
 first_name TEXT NOT NULL, last_name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
 phone TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, branch_id INTEGER REFERENCES branches(id)
);
CREATE TABLE IF NOT EXISTS accounts (
 id INTEGER PRIMARY KEY, account_number TEXT UNIQUE NOT NULL,
 client_id INTEGER NOT NULL REFERENCES clients(id), account_type TEXT NOT NULL CHECK(account_type IN ('COURANT','EPARGNE')),
 balance_cents INTEGER NOT NULL DEFAULT 0 CHECK(balance_cents >= 0), currency TEXT NOT NULL DEFAULT 'DZD',
 status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','FROZEN','CLOSED')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, version INTEGER NOT NULL DEFAULT 0, branch_id INTEGER REFERENCES branches(id)
);
CREATE TABLE IF NOT EXISTS transactions (
 id INTEGER PRIMARY KEY, reference TEXT UNIQUE NOT NULL, transaction_type TEXT NOT NULL,
 source_account_id INTEGER REFERENCES accounts(id), destination_account_id INTEGER REFERENCES accounts(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), status TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '', idempotency_key TEXT UNIQUE, request_hash TEXT NOT NULL DEFAULT '', created_by INTEGER REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ledger_entries (
 id INTEGER PRIMARY KEY, transaction_id INTEGER NOT NULL REFERENCES transactions(id),
 account_id INTEGER REFERENCES accounts(id), ledger_account_code TEXT NOT NULL,
 entry_side TEXT NOT NULL CHECK(entry_side IN ('DEBIT','CREDIT')),
 amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK ((account_id IS NOT NULL AND ledger_account_code = 'CUSTOMER_LIABILITY') OR
        (account_id IS NULL AND ledger_account_code IN ('CASH_ASSET','BANK_CLEARING','INTEREST_EXPENSE','FEE_REVENUE')))
);
CREATE TABLE IF NOT EXISTS approval_requests (
 id INTEGER PRIMARY KEY, reference TEXT UNIQUE NOT NULL,
 request_type TEXT NOT NULL CHECK(request_type IN ('TRANSFER')),
 source_account_id INTEGER NOT NULL REFERENCES accounts(id),
 destination_account_id INTEGER NOT NULL REFERENCES accounts(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
 description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','APPROVED','REJECTED')),
 idempotency_key TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL,
 requested_by INTEGER NOT NULL REFERENCES users(id), reviewed_by INTEGER REFERENCES users(id),
 review_note TEXT NOT NULL DEFAULT '', transaction_id INTEGER REFERENCES transactions(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_approval_status ON approval_requests(status, created_at DESC);
CREATE TABLE IF NOT EXISTS audit_logs (
 id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), action TEXT NOT NULL,
 entity_type TEXT NOT NULL, entity_id INTEGER, details TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS login_attempts (
 username_key TEXT NOT NULL, client_ip TEXT NOT NULL, failed_count INTEGER NOT NULL DEFAULT 0,
 locked_until REAL NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(username_key, client_ip)
);
CREATE TABLE IF NOT EXISTS mfa_recovery_codes (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 code_hash TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_mfa_recovery_user ON mfa_recovery_codes(user_id, used_at);
CREATE TABLE IF NOT EXISTS auth_sessions (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 token_id TEXT NOT NULL UNIQUE, client_ip TEXT NOT NULL DEFAULT '', user_agent TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 expires_at REAL NOT NULL, revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_active ON auth_sessions(user_id, revoked_at, expires_at);
CREATE TABLE IF NOT EXISTS notifications (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 category TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL,
 entity_type TEXT NOT NULL DEFAULT '', entity_id INTEGER, read_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_notifications_user_created ON notifications(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(user_id, read_at);
CREATE INDEX IF NOT EXISTS idx_accounts_client ON accounts(client_id);
CREATE INDEX IF NOT EXISTS idx_transactions_source ON transactions(source_account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_destination ON transactions(destination_account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries(account_id);
CREATE INDEX IF NOT EXISTS idx_ledger_transaction ON ledger_entries(transaction_id);
"""

_pg_pool = None
_pg_pool_opened = False
_pg_pool_lock = RLock()
_request_connections: ContextVar[set | None] = ContextVar("bankservices_request_connections", default=None)


def _pool_settings() -> tuple[int, int, float]:
    """Read bounded pool settings so a bad .env cannot create an unsafe pool."""
    try:
        minimum = int(os.getenv("BANK_DB_POOL_MIN", "1"))
        maximum = int(os.getenv("BANK_DB_POOL_MAX", "10"))
        timeout = float(os.getenv("BANK_DB_POOL_TIMEOUT", "10"))
    except ValueError as exc:
        raise RuntimeError("Database pool settings must be numeric") from exc
    if not (1 <= minimum <= maximum <= 50):
        raise RuntimeError("Database pool sizes must satisfy 1 <= MIN <= MAX <= 50")
    if not (1 <= timeout <= 120):
        raise RuntimeError("BANK_DB_POOL_TIMEOUT must be between 1 and 120 seconds")
    return minimum, maximum, timeout


def _postgres_connection_options() -> str:
    """Return bounded server-side timeouts for every pooled connection.

    These settings prevent indefinitely blocked requests and abandoned open
    transactions from consuming the finite database connection budget. They
    are applied by libpq at connection time and do not change database data.
    """
    settings = (
        ("BANK_DB_STATEMENT_TIMEOUT_MS", 30000, 1000, 600000, "statement_timeout"),
        ("BANK_DB_LOCK_TIMEOUT_MS", 5000, 100, 120000, "lock_timeout"),
        ("BANK_DB_IDLE_TRANSACTION_TIMEOUT_MS", 30000, 1000, 600000, "idle_in_transaction_session_timeout"),
    )
    options = []
    for env_name, default, minimum, maximum, setting_name in settings:
        try:
            value = int(os.getenv(env_name, str(default)))
        except ValueError as exc:
            raise RuntimeError(f"{env_name} must be an integer number of milliseconds") from exc
        if not minimum <= value <= maximum:
            raise RuntimeError(f"{env_name} must be between {minimum} and {maximum} milliseconds")
        options.extend(("-c", f"{setting_name}={value}"))
    options.extend(("-c", "application_name=sereva-bank-api"))
    return " ".join(options)


def open_pool() -> None:
    """Create and warm the PostgreSQL connection pool during application startup."""
    global _pg_pool, _pg_pool_opened
    if DB_BACKEND != "postgresql":
        return
    with _pg_pool_lock:
        if _pg_pool is not None and _pg_pool.closed:
            _pg_pool = None
            _pg_pool_opened = False
        if _pg_pool is None:
            _pg_pool_opened = False
            try:
                from psycopg_pool import ConnectionPool
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL pooling is enabled but psycopg_pool is missing. "
                    "Reinstall dependencies with: pip install -r requirements.txt"
                ) from exc
            minimum, maximum, timeout = _pool_settings()
            _pg_pool = ConnectionPool(
                conninfo=DATABASE_URL,
                min_size=minimum,
                max_size=maximum,
                timeout=timeout,
                kwargs={
                    "autocommit": True,
                    "row_factory": _hybrid_row_factory,
                    "connect_timeout": min(10, int(timeout)),
                    "options": _postgres_connection_options(),
                },
                open=False,
                name="bankservices-postgres",
            )
        # A newly constructed psycopg ConnectionPool(open=False) is expected to
        # report closed=True until open() is called. Do not reject that initial
        # state: the branch above already discards a previously closed pool.
        if not _pg_pool_opened:
            _, _, timeout = _pool_settings()
            _pg_pool.open(wait=True, timeout=timeout)
            _pg_pool_opened = True
        if _pg_pool.closed:
            # Defensive postcondition: open() must leave the pool usable.
            _pg_pool = None
            _pg_pool_opened = False
            raise RuntimeError("PostgreSQL connection pool failed to open")


def close_pool() -> None:
    """Stop pool workers cleanly during application shutdown."""
    global _pg_pool, _pg_pool_opened
    with _pg_pool_lock:
        pool = _pg_pool
        _pg_pool = None
        _pg_pool_opened = False
    if pool is not None and not pool.closed:
        pool.close(timeout=5.0)


def pool_stats() -> dict[str, int | float]:
    """Expose bounded, non-sensitive PostgreSQL pool telemetry.

    Never return connection strings, usernames, hosts, or database names here.
    Missing counters are treated as zero for psycopg-pool version compatibility.
    """
    if DB_BACKEND != "postgresql" or _pg_pool is None or _pg_pool.closed:
        return {
            "pool_size": 0, "pool_min": 0, "pool_max": 0,
            "pool_available": 0, "pool_waiting": 0,
            "requests_num": 0, "requests_errors": 0,
            "requests_queued": 0, "requests_usage_ms": 0.0,
            "pool_utilization_pct": 0.0,
        }
    stats = _pg_pool.get_stats()
    minimum, maximum, _ = _pool_settings()
    size = max(0, int(stats.get("pool_size", 0)))
    available = max(0, int(stats.get("pool_available", 0)))
    waiting = max(0, int(stats.get("requests_waiting", 0)))
    utilization = ((size - available) / size * 100.0) if size else 0.0
    return {
        "pool_size": size,
        "pool_min": minimum,
        "pool_max": maximum,
        "pool_available": available,
        "pool_waiting": waiting,
        "requests_num": max(0, int(stats.get("requests_num", 0))),
        "requests_errors": max(0, int(stats.get("requests_errors", 0))),
        "requests_queued": max(0, int(stats.get("requests_queued", 0))),
        "requests_usage_ms": max(0.0, float(stats.get("usage_ms", 0.0))),
        "pool_utilization_pct": round(min(100.0, max(0.0, utilization)), 2),
    }


def connect():
    if DB_BACKEND == "postgresql":
        open_pool()
        with _pg_pool_lock:
            pool = _pg_pool
        if pool is None or pool.closed:
            raise RuntimeError("PostgreSQL connection pool is not available")
        release_context = pool.connection()
        raw = release_context.__enter__()
        con = PgConnection(raw, release_context)
        active = _request_connections.get()
        if active is not None:
            active.add(con)
        return con
    con = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 15000")
    active = _request_connections.get()
    if active is not None:
        active.add(con)
    return con


@contextmanager
def connection_scope():
    """Ensure any pooled connections left open by one HTTP request are released."""
    active: set = set()
    token = _request_connections.set(active)
    try:
        yield
    finally:
        try:
            for con in tuple(active):
                try:
                    con.close()
                except Exception:
                    # A cleanup error must not mask the HTTP response or original exception.
                    pass
        finally:
            _request_connections.reset(token)


@contextmanager
def managed_connection():
    """Yield a DB connection and always release/close it, including on errors."""
    con = connect()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def transaction(immediate: bool = True):
    con = connect()
    try:
        con.execute(("BEGIN" if DB_BACKEND == "postgresql" else "BEGIN IMMEDIATE") if immediate else "BEGIN")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def _postgres_schema(sql: str) -> list[str]:
    """Translate the constrained SQLite DDL into PostgreSQL DDL for v1 baseline."""
    sql = re.sub(r"PRAGMA[^;]*;", "", sql, flags=re.I)
    sql = re.sub(r"\bid\s+INTEGER\s+PRIMARY KEY\b", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"\bINTEGER\b", "BIGINT", sql, flags=re.I)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql, flags=re.I)
    sql = re.sub(r"(TEXT(?:\s+NOT NULL)?\s+DEFAULT)\s+CURRENT_TIMESTAMP\b", r"\1 (CURRENT_TIMESTAMP::text)", sql, flags=re.I)
    sql = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
    return [part.strip() for part in sql.split(";") if part.strip()]

def init_db():
    if DB_BACKEND == "postgresql":
        con = connect()
        migration_lock_key = 728_003
        migration_lock_acquired = False
        try:
            # Serialize schema upgrades across multiple application workers.
            con.execute("SELECT pg_advisory_lock(?)", (migration_lock_key,))
            migration_lock_acquired = True
            con.execute("CREATE TABLE IF NOT EXISTS bank_schema_migrations (version BIGINT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            applied = con.execute("SELECT version FROM bank_schema_migrations WHERE version=1").fetchone()
            if not applied:
                for statement in _postgres_schema(SCHEMA):
                    con.execute(statement)
                con.execute("INSERT INTO branches(code,name,address) VALUES('HQ','Head Office','') ON CONFLICT(code) DO NOTHING")
                con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_one_customer_login_per_client ON users(client_id) WHERE role='CUSTOMER' AND client_id IS NOT NULL")
                con.execute("DO $$ BEGIN ALTER TABLE users ADD CONSTRAINT fk_users_client FOREIGN KEY(client_id) REFERENCES clients(id); EXCEPTION WHEN duplicate_object THEN NULL; END $$")
                con.execute("""CREATE OR REPLACE FUNCTION bankservices_assert_balanced_ledger() RETURNS trigger AS $$
                DECLARE txid BIGINT; debit_total BIGINT; credit_total BIGINT; entry_count BIGINT;
                BEGIN
                    IF TG_TABLE_NAME = 'transactions' THEN
                        IF TG_OP = 'DELETE' THEN txid := OLD.id; ELSE txid := NEW.id; END IF;
                    ELSE
                        IF TG_OP = 'DELETE' THEN txid := OLD.transaction_id; ELSE txid := NEW.transaction_id; END IF;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM transactions WHERE id = txid) THEN RETURN NULL; END IF;
                    SELECT COUNT(*), COALESCE(SUM(amount_cents) FILTER (WHERE entry_side='DEBIT'),0),
                           COALESCE(SUM(amount_cents) FILTER (WHERE entry_side='CREDIT'),0)
                    INTO entry_count, debit_total, credit_total FROM ledger_entries WHERE transaction_id=txid;
                    IF entry_count < 2 OR debit_total <> credit_total THEN
                        RAISE EXCEPTION 'Unbalanced or incomplete ledger for transaction %', txid;
                    END IF;
                    RETURN NULL;
                END; $$ LANGUAGE plpgsql""")
                con.execute("DROP TRIGGER IF EXISTS trg_transactions_balanced_ledger ON transactions")
                con.execute("DROP TRIGGER IF EXISTS trg_ledger_entries_balanced ON ledger_entries")
                con.execute("CREATE CONSTRAINT TRIGGER trg_transactions_balanced_ledger AFTER INSERT OR UPDATE OR DELETE ON transactions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bankservices_assert_balanced_ledger()")
                con.execute("CREATE CONSTRAINT TRIGGER trg_ledger_entries_balanced AFTER INSERT OR UPDATE OR DELETE ON ledger_entries DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bankservices_assert_balanced_ledger()")
                con.execute("INSERT INTO bank_schema_migrations(version) VALUES(1) ON CONFLICT(version) DO NOTHING")
            applied_v2 = con.execute("SELECT version FROM bank_schema_migrations WHERE version=2").fetchone()
            if not applied_v2:
                # Strengthen the ledger invariant for existing installations too:
                # each side must equal the transaction amount, not merely each other.
                con.execute("""CREATE OR REPLACE FUNCTION bankservices_assert_balanced_ledger() RETURNS trigger AS $$
                DECLARE txid BIGINT; debit_total BIGINT; credit_total BIGINT; entry_count BIGINT; transaction_amount BIGINT;
                BEGIN
                    IF TG_TABLE_NAME = 'transactions' THEN
                        IF TG_OP = 'DELETE' THEN txid := OLD.id; ELSE txid := NEW.id; END IF;
                    ELSE
                        IF TG_OP = 'DELETE' THEN txid := OLD.transaction_id; ELSE txid := NEW.transaction_id; END IF;
                    END IF;
                    SELECT amount_cents INTO transaction_amount FROM transactions WHERE id = txid;
                    IF NOT FOUND THEN RETURN NULL; END IF;
                    SELECT COUNT(*), COALESCE(SUM(amount_cents) FILTER (WHERE entry_side='DEBIT'),0),
                           COALESCE(SUM(amount_cents) FILTER (WHERE entry_side='CREDIT'),0)
                    INTO entry_count, debit_total, credit_total FROM ledger_entries WHERE transaction_id=txid;
                    IF entry_count < 2 OR debit_total <> credit_total OR debit_total <> transaction_amount THEN
                        RAISE EXCEPTION 'Unbalanced or incomplete ledger for transaction %', txid;
                    END IF;
                    RETURN NULL;
                END; $$ LANGUAGE plpgsql""")
                con.execute("DROP TRIGGER IF EXISTS trg_transactions_balanced_ledger ON transactions")
                con.execute("DROP TRIGGER IF EXISTS trg_ledger_entries_balanced ON ledger_entries")
                con.execute("CREATE CONSTRAINT TRIGGER trg_transactions_balanced_ledger AFTER INSERT OR UPDATE OR DELETE ON transactions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bankservices_assert_balanced_ledger()")
                con.execute("CREATE CONSTRAINT TRIGGER trg_ledger_entries_balanced AFTER INSERT OR UPDATE OR DELETE ON ledger_entries DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bankservices_assert_balanced_ledger()")
                con.execute("INSERT INTO bank_schema_migrations(version) VALUES(2) ON CONFLICT(version) DO NOTHING")
            from app.migrations.runner import apply_migrations
            apply_migrations(con, backend="postgresql")
            return
        finally:
            if migration_lock_acquired:
                try:
                    con.execute("SELECT pg_advisory_unlock(?)", (migration_lock_key,))
                except Exception:
                    # Closing the session also releases its advisory lock.
                    pass
            con.close()
    con = connect()
    try:
        con.executescript(SCHEMA)
        user_columns = {row['name'] for row in con.execute('PRAGMA table_info(users)').fetchall()}
        for column, definition in [('mfa_enabled', 'INTEGER NOT NULL DEFAULT 0'), ('mfa_secret', 'TEXT'), ('mfa_pending_secret', 'TEXT'), ('mfa_last_step', 'INTEGER NOT NULL DEFAULT 0')]:
            if column not in user_columns:
                con.execute(f'ALTER TABLE users ADD COLUMN {column} {definition}')
        for table, column in [('users','branch_id'), ('clients','branch_id'), ('accounts','branch_id')]:
            columns = {row['name'] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in columns:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER REFERENCES branches(id)")
        con.execute("INSERT OR IGNORE INTO branches(code,name,address) VALUES('HQ','Head Office','')")
        main_branch = con.execute("SELECT id FROM branches WHERE code='HQ'").fetchone()['id']
        con.execute("UPDATE users SET branch_id=? WHERE branch_id IS NULL AND role!='CUSTOMER'", (main_branch,))
        con.execute("UPDATE clients SET branch_id=? WHERE branch_id IS NULL", (main_branch,))
        con.execute("UPDATE accounts SET branch_id=(SELECT branch_id FROM clients WHERE clients.id=accounts.client_id) WHERE branch_id IS NULL")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_one_customer_login_per_client ON users(client_id) WHERE role='CUSTOMER' AND client_id IS NOT NULL")
        from app.migrations.runner import apply_migrations
        apply_migrations(con, backend="sqlite")
    finally:
        con.close()

