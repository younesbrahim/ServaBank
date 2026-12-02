"""Introduce a database-backed currency catalog for admin-managed currencies.

The current ledger stores money as integer minor units with a fixed scale of
2. Therefore this catalog intentionally accepts only currencies with two
fractional digits until the accounting model is migrated to per-currency
minor-unit scaling. Existing DZD/EUR records are retained unchanged.
"""
from __future__ import annotations

import re

VERSION = 20
DESCRIPTION = "Admin-managed currency catalog and dynamic financial currency constraints"

_CORE_CURRENCY_TABLES = (
    "accounts",
    "transactions",
    "ledger_entries",
    "approval_requests",
    "cash_sessions",
    "cash_movements",
    "transfer_limits",
)
_CURRENCY_REFERENCE_TABLES = ("beneficiaries", "scheduled_transfers")
_ALL_CURRENCY_TABLES = (*_CORE_CURRENCY_TABLES, *_CURRENCY_REFERENCE_TABLES)

_CURRENCY_CHECK = re.compile(
    r"\s*CHECK\s*\(\s*currency\s+IN\s*\(\s*'DZD'\s*,\s*'EUR'\s*\)\s*\)",
    re.IGNORECASE,
)


def _sqlite_create_currency_table(connection) -> None:
    connection.execute(
        """CREATE TABLE IF NOT EXISTS currencies (
            code TEXT PRIMARY KEY CHECK(length(code)=3 AND code=upper(code) AND code NOT GLOB '*[^A-Z]*'),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 2 AND 80),
            symbol TEXT NOT NULL CHECK(length(symbol) BETWEEN 1 AND 8),
            minor_units INTEGER NOT NULL DEFAULT 2 CHECK(minor_units=2),
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
            created_by INTEGER REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )


def _postgres_create_currency_table(connection) -> None:
    connection.execute(
        """CREATE TABLE IF NOT EXISTS currencies (
            code TEXT PRIMARY KEY CHECK(code ~ '^[A-Z]{3}$'),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 2 AND 80),
            symbol TEXT NOT NULL CHECK(length(symbol) BETWEEN 1 AND 8),
            minor_units SMALLINT NOT NULL DEFAULT 2 CHECK(minor_units=2),
            active SMALLINT NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
            created_by BIGINT REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP::text)
        )"""
    )


def _seed_builtins(connection) -> None:
    if getattr(connection, "raw", None) is not None:
        # The project adapter translates qmark placeholders for PostgreSQL.
        connection.execute(
            "INSERT INTO currencies(code,name,symbol,minor_units,active) VALUES(?,?,?,?,1) "
            "ON CONFLICT(code) DO NOTHING",
            ("DZD", "Algerian dinar", "د.ج", 2),
        )
        connection.execute(
            "INSERT INTO currencies(code,name,symbol,minor_units,active) VALUES(?,?,?,?,1) "
            "ON CONFLICT(code) DO NOTHING",
            ("EUR", "Euro", "€", 2),
        )
    else:
        connection.execute(
            "INSERT OR IGNORE INTO currencies(code,name,symbol,minor_units,active) VALUES(?,?,?,?,1)",
            ("DZD", "Algerian dinar", "د.ج", 2),
        )
        connection.execute(
            "INSERT OR IGNORE INTO currencies(code,name,symbol,minor_units,active) VALUES(?,?,?,?,1)",
            ("EUR", "Euro", "€", 2),
        )


def _rebuild_sqlite_currency_tables(connection) -> None:
    """Remove legacy DZD/EUR CHECKs without losing rows, indexes or triggers.

    All triggers are temporarily dropped because SQLite validates trigger SQL
    against referenced tables while a parent table is rebuilt. They are
    recreated after every affected table has its final name again. Foreign key
    checks are deferred until the surrounding migration transaction commits.
    """
    connection.execute("PRAGMA defer_foreign_keys=ON")
    trigger_rows = connection.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL ORDER BY name"
    ).fetchall()
    index_rows = connection.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL "
        "AND tbl_name IN (" + ",".join("?" for _ in _CORE_CURRENCY_TABLES if _ != "accounts") + ") ORDER BY name",
        tuple(table for table in _CORE_CURRENCY_TABLES if table != "accounts"),
    ).fetchall()

    for row in trigger_rows:
        connection.execute(f'DROP TRIGGER "{row["name"]}"')

    for table in _CORE_CURRENCY_TABLES:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not row or not row["sql"]:
            continue
        original_sql = row["sql"]
        relaxed_sql, removed = _CURRENCY_CHECK.subn("", original_sql)
        if removed == 0:
            # accounts does not carry the legacy table CHECK; it is guarded by
            # dedicated triggers, which are replaced with catalog-aware ones.
            continue
        temporary = f"_sereva_currency_v20_{table}"
        create_sql, replaced = re.subn(
            rf"^(CREATE TABLE(?:\s+IF NOT EXISTS)?\s+){re.escape(table)}\b",
            rf"\g<1>{temporary}",
            relaxed_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        if replaced != 1:
            raise RuntimeError(f"Could not safely prepare SQLite table rebuild for {table}")
        connection.execute(create_sql)
        columns = [
            item["name"]
            for item in connection.execute(f"PRAGMA table_info({table})").fetchall()
        ]
        quoted = ",".join('"' + name.replace('"', '""') + '"' for name in columns)
        connection.execute(
            f"INSERT INTO {temporary}({quoted}) SELECT {quoted} FROM {table}"
        )
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE {temporary} RENAME TO {table}")

    # Recreate indexes that belonged to rebuilt tables. Auto-indexes created
    # from UNIQUE/PRIMARY KEY constraints have sql=NULL and are recreated by
    # each table definition itself.
    for row in index_rows:
        connection.execute(row["sql"])

    # Recreate every original trigger except the two hard-coded account-currency
    # allow-lists; those are replaced below by catalog-based guards.
    for row in trigger_rows:
        if row["name"] in {"trg_accounts_currency_insert", "trg_accounts_currency_update"}:
            continue
        connection.execute(row["sql"])


def _sqlite_catalog_guards(connection) -> None:
    for table in _ALL_CURRENCY_TABLES:
        for operation in ("insert", "update"):
            trigger = f"trg_{table}_currency_catalog_{operation}"
            connection.execute(f'DROP TRIGGER IF EXISTS "{trigger}"')
            if operation == "insert":
                event = f"BEFORE INSERT ON {table}"
                condition = "NEW.currency"
            else:
                event = f"BEFORE UPDATE OF currency ON {table}"
                condition = "NEW.currency"
            connection.execute(
                f"""CREATE TRIGGER {trigger}
                {event}
                WHEN NOT EXISTS (SELECT 1 FROM currencies c WHERE c.code={condition} AND c.active=1)
                BEGIN SELECT RAISE(ABORT,'Currency is not active in the currency catalog'); END"""
            )

    connection.execute("DROP TRIGGER IF EXISTS trg_currencies_no_delete")
    connection.execute("""CREATE TRIGGER trg_currencies_no_delete
        BEFORE DELETE ON currencies
        BEGIN SELECT RAISE(ABORT,'Currency catalog entries cannot be deleted; deactivate instead'); END""")
    connection.execute("DROP TRIGGER IF EXISTS trg_currencies_deactivation_guard")
    connection.execute("""CREATE TRIGGER trg_currencies_deactivation_guard
        BEFORE UPDATE OF active ON currencies
        WHEN NEW.active=0 AND OLD.active=1 AND (
            EXISTS(SELECT 1 FROM accounts WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM transactions WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM ledger_entries WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM approval_requests WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM cash_sessions WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM cash_movements WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM transfer_limits WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM beneficiaries WHERE currency=OLD.code)
            OR EXISTS(SELECT 1 FROM scheduled_transfers WHERE currency=OLD.code)
        )
        BEGIN SELECT RAISE(ABORT,'Currency is in use and cannot be deactivated'); END""")


def _postgres_currency_guards(connection) -> None:
    tables_with_currency = [*_CORE_CURRENCY_TABLES, "beneficiaries", "scheduled_transfers"]
    # Drop only legacy checks that encode the old fixed DZD/EUR catalog.
    constraints = connection.execute(
        """SELECT c.relname AS table_name, k.conname AS constraint_name,
                  pg_get_constraintdef(k.oid) AS definition
           FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
           WHERE k.contype='c' AND c.relname = ANY(?)""",
        (list(_ALL_CURRENCY_TABLES),),
    ).fetchall()
    for row in constraints:
        if "currency" in str(row["definition"]).lower() and any(
            code in str(row["definition"]) for code in ("DZD", "EUR")
        ):
            table = row["table_name"]
            constraint = row["constraint_name"]
            connection.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT "{constraint}"')

    # Catalog foreign keys are the final database-level guard. NOT VALID avoids
    # a long initial table scan; VALIDATE then confirms all existing DZD/EUR rows.
    for table in tables_with_currency:
        exists = connection.execute(
            "SELECT 1 FROM pg_constraint WHERE conname=? AND conrelid=?::regclass",
            (f"fk_{table}_currency_catalog", table),
        ).fetchone()
        if not exists:
            connection.execute(
                f'ALTER TABLE "{table}" ADD CONSTRAINT "fk_{table}_currency_catalog" '
                "FOREIGN KEY(currency) REFERENCES currencies(code) NOT VALID"
            )
            connection.execute(
                f'ALTER TABLE "{table}" VALIDATE CONSTRAINT "fk_{table}_currency_catalog"'
            )

    connection.execute("""CREATE OR REPLACE FUNCTION bankservices_currency_catalog_deactivation_guard()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.active=0 AND OLD.active=1 AND (
                EXISTS(SELECT 1 FROM accounts WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM transactions WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM ledger_entries WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM approval_requests WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM cash_sessions WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM cash_movements WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM transfer_limits WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM beneficiaries WHERE currency=OLD.code)
                OR EXISTS(SELECT 1 FROM scheduled_transfers WHERE currency=OLD.code)
            ) THEN
                RAISE EXCEPTION 'Currency is in use and cannot be deactivated';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
    connection.execute("DROP TRIGGER IF EXISTS trg_currencies_deactivation_guard ON currencies")
    connection.execute("""CREATE TRIGGER trg_currencies_deactivation_guard
        BEFORE UPDATE OF active ON currencies FOR EACH ROW
        EXECUTE FUNCTION bankservices_currency_catalog_deactivation_guard()""")
    connection.execute("""CREATE OR REPLACE FUNCTION bankservices_currency_no_delete()
        RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'Currency catalog entries cannot be deleted; deactivate instead'; END;
        $$ LANGUAGE plpgsql""")
    connection.execute("DROP TRIGGER IF EXISTS trg_currencies_no_delete ON currencies")
    connection.execute("""CREATE TRIGGER trg_currencies_no_delete
        BEFORE DELETE ON currencies FOR EACH ROW EXECUTE FUNCTION bankservices_currency_no_delete()""")

    # Foreign keys protect referential integrity; this trigger additionally
    # prevents new activity from using a catalog entry after an admin disables it.
    connection.execute("""CREATE OR REPLACE FUNCTION bankservices_active_currency_guard()
        RETURNS trigger AS $$
        BEGIN
            -- Serialize account/transaction creation with catalog deactivation.
            -- FOR SHARE conflicts with the UPDATE lock acquired when an admin
            -- changes active, closing the check-then-insert race.
            PERFORM 1 FROM currencies c
             WHERE c.code=NEW.currency AND c.active=1 FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Currency is not active in the currency catalog';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
    for table in tables_with_currency:
        for operation, event in (("insert", "INSERT"), ("update", "UPDATE OF currency")):
            trigger = f"trg_{table}_active_currency_{operation}"
            connection.execute(f'DROP TRIGGER IF EXISTS "{trigger}" ON "{table}"')
            connection.execute(
                f'CREATE TRIGGER "{trigger}" BEFORE {event} ON "{table}" '
                "FOR EACH ROW EXECUTE FUNCTION bankservices_active_currency_guard()"
            )


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend == "sqlite":
        _sqlite_create_currency_table(connection)
        _seed_builtins(connection)
        _rebuild_sqlite_currency_tables(connection)
        _sqlite_catalog_guards(connection)
    elif backend == "postgresql":
        _postgres_create_currency_table(connection)
        _seed_builtins(connection)
        _postgres_currency_guards(connection)
        connection.execute("CREATE INDEX IF NOT EXISTS idx_currencies_active_code ON currencies(active,code)")
    else:
        raise ValueError(f"Unsupported database backend: {backend}")
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_currencies_name_ci ON currencies(lower(name))")
