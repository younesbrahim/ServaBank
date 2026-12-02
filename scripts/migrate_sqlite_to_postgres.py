"""One-way data migration from the legacy SQLite store into an empty PostgreSQL DB.

Set DATABASE_URL and BANKSERVICES_DB_PATH in .env, then run:
    python scripts/migrate_sqlite_to_postgres.py
The destination must be empty. Always keep a verified SQLite backup.
"""
import os
import sqlite3
from pathlib import Path
from dotenv import load_dotenv
import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
DB_PATH = Path(os.getenv("BANKSERVICES_DB_PATH", ROOT / "bankservices.db"))
DATABASE_URL = os.getenv("DATABASE_URL", "")
TABLES = [
    "branches", "clients", "users", "accounts", "transactions",
    "approval_requests", "ledger_entries", "audit_logs", "login_attempts",
    "mfa_recovery_codes", "auth_sessions", "notifications",
]

def main():
    if not DATABASE_URL.startswith(("postgresql://", "postgres://")):
        raise SystemExit("DATABASE_URL must point to PostgreSQL in .env")
    if not DB_PATH.exists():
        raise SystemExit(f"SQLite source not found: {DB_PATH}")
    source = sqlite3.connect(DB_PATH)
    source.row_factory = sqlite3.Row
    source_tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing_source = set(TABLES) - source_tables
    if missing_source:
        source.close()
        raise SystemExit("SQLite source is missing required tables: " + ", ".join(sorted(missing_source)))
    with psycopg.connect(DATABASE_URL) as target:
        with target.cursor() as cur:
            cur.execute("SELECT to_regclass('public.users')")
            if cur.fetchone()[0] is None:
                raise SystemExit("PostgreSQL schema not initialized. Start BankServices once with DATABASE_URL first.")
            cur.execute("SELECT COUNT(*) FROM users")
            user_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM clients")
            client_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM transactions")
            transaction_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM audit_logs")
            audit_count = cur.fetchone()[0]
            # Check every imported table, not only a subset: hidden rows in an
            # auxiliary table could otherwise survive the migration or collide.
            destination_counts = {}
            for table in TABLES:
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                destination_counts[table] = cur.fetchone()[0]
            nonempty = {table: count for table, count in destination_counts.items() if count}
            if nonempty:
                raise SystemExit("Destination PostgreSQL contains data: " + repr(nonempty) + ". Use a newly initialized empty database.")
            # The schema initializer creates only an empty HQ branch. Remove it so source IDs can be preserved.
            cur.execute("DELETE FROM branches WHERE code='HQ'")
            migrated_counts = {}
            for table in TABLES:
                rows = source.execute(f'SELECT * FROM "{table}"').fetchall()
                migrated_counts[table] = len(rows)
                if not rows:
                    continue
                columns = rows[0].keys()
                statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(",").join(map(sql.Identifier, columns)),
                    sql.SQL(",").join(sql.Placeholder() for _ in columns),
                )
                cur.executemany(statement, [tuple(row[column] for column in columns) for row in rows])
            cur.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP::text WHERE revoked_at IS NULL")
            for table in TABLES:
                if table == "login_attempts":
                    continue
                cur.execute(sql.SQL("SELECT setval(pg_get_serial_sequence({}, 'id'), COALESCE(MAX(id),1), MAX(id) IS NOT NULL) FROM {}").format(sql.Literal(table), sql.Identifier(table)))
            for table, expected in migrated_counts.items():
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                actual = cur.fetchone()[0]
                if actual != expected:
                    raise RuntimeError(f"Row-count verification failed for {table}: expected {expected}, got {actual}")
        target.commit()
    source.close()
    print("Migration completed. Verified row counts:")
    for table, count in migrated_counts.items():
        print(f"  {table}: {count}")
    print("All migrated auth sessions were revoked. Verify ledger integrity and backups before switching traffic.")

if __name__ == "__main__":
    main()
