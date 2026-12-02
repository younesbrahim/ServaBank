"""Make posted ledger journal rows append-only.

Corrections must be represented by a new compensating transaction rather than
rewriting or deleting historical accounting entries. This migration is additive
and deliberately does not inspect, rewrite, or delete existing journal rows.
"""

VERSION = 10
DESCRIPTION = "Append-only financial ledger entries"


def upgrade(connection, backend: str | None = None) -> None:
    if backend is None:
        from app.database import DB_BACKEND
        backend = DB_BACKEND

    if backend == "postgresql":
        connection.execute("""
            CREATE OR REPLACE FUNCTION bankservices_reject_ledger_entry_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION
                    'Posted ledger entries are immutable; create a compensating transaction instead.'
                    USING ERRCODE = '55000';
                RETURN OLD;
            END;
            $$ LANGUAGE plpgsql
        """)
        connection.execute("DROP TRIGGER IF EXISTS trg_ledger_entries_immutable ON ledger_entries")
        connection.execute("""
            CREATE TRIGGER trg_ledger_entries_immutable
            BEFORE UPDATE OR DELETE ON ledger_entries
            FOR EACH ROW EXECUTE FUNCTION bankservices_reject_ledger_entry_mutation()
        """)
    elif backend == "sqlite":
        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_immutable_update
            BEFORE UPDATE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT,
                    'Posted ledger entries are immutable; create a compensating transaction instead.');
            END
        """)
        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_immutable_delete
            BEFORE DELETE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT,
                    'Posted ledger entries are immutable; create a compensating transaction instead.');
            END
        """)
    else:
        raise ValueError(f"Unsupported database backend: {backend}")
