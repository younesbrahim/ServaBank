"""Add EUR-aware accounts, journal entries, transfers and cash sessions.

All historic rows are retained and assigned DZD by default. Existing EUR account
rows (if any) are backfilled from their source account; account balances are never
recalculated or converted by this migration.
"""
from __future__ import annotations

VERSION = 5
DESCRIPTION = "DZD/EUR currency-safe banking and teller cash sessions"
SUPPORTED_CURRENCIES = ("DZD", "EUR")


def upgrade(connection, backend: str | None = None) -> None:
    if backend is None:
        from app.database import DB_BACKEND
        backend = DB_BACKEND
    if backend not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database backend: {backend}")

    # Currency is explicit on every financial object. The old records remain DZD.
    connection.execute(
        "ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT 'DZD' "
        "CHECK(currency IN ('DZD','EUR'))"
    )
    connection.execute(
        "ALTER TABLE ledger_entries ADD COLUMN currency TEXT NOT NULL DEFAULT 'DZD' "
        "CHECK(currency IN ('DZD','EUR'))"
    )
    connection.execute(
        "ALTER TABLE approval_requests ADD COLUMN currency TEXT NOT NULL DEFAULT 'DZD' "
        "CHECK(currency IN ('DZD','EUR'))"
    )
    connection.execute(
        "ALTER TABLE cash_sessions ADD COLUMN currency TEXT NOT NULL DEFAULT 'DZD' "
        "CHECK(currency IN ('DZD','EUR'))"
    )
    connection.execute(
        "ALTER TABLE cash_movements ADD COLUMN currency TEXT NOT NULL DEFAULT 'DZD' "
        "CHECK(currency IN ('DZD','EUR'))"
    )

    connection.execute(
        "UPDATE transactions SET currency=COALESCE((SELECT currency FROM accounts "
        "WHERE accounts.id=transactions.source_account_id),"
        "(SELECT currency FROM accounts WHERE accounts.id=transactions.destination_account_id),'DZD')"
    )
    connection.execute(
        "UPDATE ledger_entries SET currency=COALESCE((SELECT currency FROM transactions "
        "WHERE transactions.id=ledger_entries.transaction_id),'DZD')"
    )
    connection.execute(
        "UPDATE approval_requests SET currency=COALESCE((SELECT currency FROM accounts "
        "WHERE accounts.id=approval_requests.source_account_id),'DZD')"
    )
    connection.execute(
        "UPDATE cash_movements SET currency=COALESCE((SELECT currency FROM cash_sessions "
        "WHERE cash_sessions.id=cash_movements.session_id),'DZD')"
    )

    connection.execute("DROP INDEX IF EXISTS idx_cash_one_open_per_teller")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_cash_one_open_per_teller_currency "
        "ON cash_sessions(teller_user_id,currency) WHERE status='OPEN'"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_accounts_currency_status ON accounts(currency,status,client_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_transactions_currency_created ON transactions(currency,created_at DESC,id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_ledger_account_currency_id ON ledger_entries(account_id,currency,id)"
    )

    if backend == "postgresql":
        connection.execute(
            "ALTER TABLE accounts ADD CONSTRAINT ck_accounts_currency_supported CHECK(currency IN ('DZD','EUR'))"
        )
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_account_currency_guard()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.currency <> OLD.currency THEN
                RAISE EXCEPTION 'Account currency is immutable after creation';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_account_currency_immutable ON accounts")
        connection.execute("""CREATE TRIGGER trg_account_currency_immutable
            BEFORE UPDATE OF currency ON accounts FOR EACH ROW
            EXECUTE FUNCTION bankservices_account_currency_guard()""")
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_set_transaction_currency()
        RETURNS trigger AS $$
        DECLARE source_currency TEXT; destination_currency TEXT;
        BEGIN
            IF TG_OP = 'UPDATE' AND EXISTS (SELECT 1 FROM ledger_entries WHERE transaction_id=OLD.id)
               AND (NEW.source_account_id IS DISTINCT FROM OLD.source_account_id
                    OR NEW.destination_account_id IS DISTINCT FROM OLD.destination_account_id
                    OR NEW.currency IS DISTINCT FROM OLD.currency) THEN
                RAISE EXCEPTION 'Posted transaction currency and accounts are immutable';
            END IF;
            IF NEW.source_account_id IS NOT NULL THEN
                SELECT currency INTO source_currency FROM accounts WHERE id=NEW.source_account_id;
            END IF;
            IF NEW.destination_account_id IS NOT NULL THEN
                SELECT currency INTO destination_currency FROM accounts WHERE id=NEW.destination_account_id;
            END IF;
            IF source_currency IS NOT NULL AND destination_currency IS NOT NULL
               AND source_currency <> destination_currency THEN
                RAISE EXCEPTION 'Cross-currency transfers require an FX workflow';
            END IF;
            NEW.currency := COALESCE(source_currency,destination_currency,NEW.currency,'DZD');
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_transactions_currency ON transactions")
        connection.execute("""CREATE TRIGGER trg_transactions_currency
            BEFORE INSERT OR UPDATE OF source_account_id,destination_account_id,currency ON transactions
            FOR EACH ROW EXECUTE FUNCTION bankservices_set_transaction_currency()""")
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_check_ledger_currency()
        RETURNS trigger AS $$
        DECLARE transaction_currency TEXT;
        BEGIN
            SELECT currency INTO transaction_currency FROM transactions WHERE id=NEW.transaction_id;
            IF transaction_currency IS NULL OR transaction_currency <> NEW.currency THEN
                RAISE EXCEPTION 'Ledger entry currency must match its transaction currency';
            END IF;
            IF NEW.account_id IS NOT NULL AND
               (SELECT currency FROM accounts WHERE id=NEW.account_id) <> transaction_currency THEN
                RAISE EXCEPTION 'Ledger account currency mismatch';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_ledger_currency ON ledger_entries")
        connection.execute("""CREATE TRIGGER trg_ledger_currency
            BEFORE INSERT OR UPDATE ON ledger_entries FOR EACH ROW
            EXECUTE FUNCTION bankservices_check_ledger_currency()""")
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_check_approval_currency()
        RETURNS trigger AS $$
        DECLARE source_currency TEXT; destination_currency TEXT;
        BEGIN
            SELECT currency INTO source_currency FROM accounts WHERE id=NEW.source_account_id;
            SELECT currency INTO destination_currency FROM accounts WHERE id=NEW.destination_account_id;
            IF source_currency IS NULL OR destination_currency IS NULL
               OR source_currency <> destination_currency OR NEW.currency <> source_currency THEN
                RAISE EXCEPTION 'Approval request currency must match both accounts';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_approval_currency ON approval_requests")
        connection.execute("""CREATE TRIGGER trg_approval_currency
            BEFORE INSERT OR UPDATE ON approval_requests FOR EACH ROW
            EXECUTE FUNCTION bankservices_check_approval_currency()""")
    else:
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_cash_session_currency_immutable
            BEFORE UPDATE OF currency ON cash_sessions WHEN NEW.currency <> OLD.currency
            BEGIN SELECT RAISE(ABORT,'Cash session currency is immutable'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_accounts_currency_insert
            BEFORE INSERT ON accounts WHEN NEW.currency NOT IN ('DZD','EUR')
            BEGIN SELECT RAISE(ABORT,'Unsupported account currency'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_accounts_currency_update
            BEFORE UPDATE OF currency ON accounts WHEN NEW.currency NOT IN ('DZD','EUR')
            BEGIN SELECT RAISE(ABORT,'Unsupported account currency'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_accounts_currency_immutable
            BEFORE UPDATE OF currency ON accounts WHEN NEW.currency <> OLD.currency
            BEGIN SELECT RAISE(ABORT,'Account currency is immutable after creation'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_guard
            BEFORE INSERT ON transactions
            WHEN NEW.source_account_id IS NOT NULL AND NEW.destination_account_id IS NOT NULL
             AND (SELECT currency FROM accounts WHERE id=NEW.source_account_id)
                 <> (SELECT currency FROM accounts WHERE id=NEW.destination_account_id)
            BEGIN SELECT RAISE(ABORT,'Cross-currency transfers require an FX workflow'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_set
            AFTER INSERT ON transactions
            BEGIN
                UPDATE transactions SET currency=COALESCE(
                    (SELECT currency FROM accounts WHERE id=NEW.source_account_id),
                    (SELECT currency FROM accounts WHERE id=NEW.destination_account_id),NEW.currency,'DZD')
                WHERE id=NEW.id;
            END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_update_guard
            BEFORE UPDATE OF source_account_id,destination_account_id ON transactions
            WHEN NEW.source_account_id IS NOT NULL AND NEW.destination_account_id IS NOT NULL
             AND (SELECT currency FROM accounts WHERE id=NEW.source_account_id)
                 <> (SELECT currency FROM accounts WHERE id=NEW.destination_account_id)
            BEGIN SELECT RAISE(ABORT,'Cross-currency transfers require an FX workflow'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_update_set
            AFTER UPDATE OF source_account_id,destination_account_id ON transactions
            BEGIN
                UPDATE transactions SET currency=COALESCE(
                    (SELECT currency FROM accounts WHERE id=NEW.source_account_id),
                    (SELECT currency FROM accounts WHERE id=NEW.destination_account_id),NEW.currency,'DZD')
                WHERE id=NEW.id;
            END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_and_ledger_guard
            BEFORE UPDATE OF source_account_id,destination_account_id,currency ON transactions
            WHEN EXISTS (SELECT 1 FROM ledger_entries WHERE transaction_id=OLD.id)
             AND (NEW.source_account_id IS NOT OLD.source_account_id
                  OR NEW.destination_account_id IS NOT OLD.destination_account_id
                  OR NEW.currency IS NOT OLD.currency)
            BEGIN SELECT RAISE(ABORT,'Posted transaction currency and accounts are immutable'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_transactions_currency_explicit_guard
            BEFORE UPDATE OF currency ON transactions
            WHEN NEW.currency <> COALESCE(
                (SELECT currency FROM accounts WHERE id=NEW.source_account_id),
                (SELECT currency FROM accounts WHERE id=NEW.destination_account_id),'DZD')
            BEGIN SELECT RAISE(ABORT,'Transaction currency must match its account currency'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_ledger_currency_insert
            BEFORE INSERT ON ledger_entries
            WHEN NEW.currency <> (SELECT currency FROM transactions WHERE id=NEW.transaction_id)
              OR (NEW.account_id IS NOT NULL AND NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.account_id))
            BEGIN SELECT RAISE(ABORT,'Ledger entry currency mismatch'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_ledger_currency_update
            BEFORE UPDATE OF currency,transaction_id,account_id ON ledger_entries
            WHEN NEW.currency <> (SELECT currency FROM transactions WHERE id=NEW.transaction_id)
              OR (NEW.account_id IS NOT NULL AND NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.account_id))
            BEGIN SELECT RAISE(ABORT,'Ledger entry currency mismatch'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_approval_currency_insert
            BEFORE INSERT ON approval_requests
            WHEN NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.source_account_id)
              OR NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.destination_account_id)
            BEGIN SELECT RAISE(ABORT,'Approval request currency mismatch'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_approval_currency_update
            BEFORE UPDATE OF currency,source_account_id,destination_account_id ON approval_requests
            WHEN NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.source_account_id)
              OR NEW.currency <> (SELECT currency FROM accounts WHERE id=NEW.destination_account_id)
            BEGIN SELECT RAISE(ABORT,'Approval request currency mismatch'); END""")

    # Cash movements must use the currency of the drawer session.
    if backend == "postgresql":
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_check_cash_currency()
        RETURNS trigger AS $$
        DECLARE session_currency TEXT;
        BEGIN
            SELECT currency INTO session_currency FROM cash_sessions WHERE id=NEW.session_id;
            IF session_currency IS NULL OR session_currency <> NEW.currency
               OR NEW.currency <> (SELECT currency FROM transactions WHERE id=NEW.transaction_id) THEN
                RAISE EXCEPTION 'Cash movement currency must match cash session and transaction';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("""CREATE OR REPLACE FUNCTION bankservices_cash_session_currency_guard()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.currency <> OLD.currency THEN
                RAISE EXCEPTION 'Cash session currency is immutable';
            END IF;
            RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_cash_session_currency_immutable ON cash_sessions")
        connection.execute("""CREATE TRIGGER trg_cash_session_currency_immutable
            BEFORE UPDATE OF currency ON cash_sessions FOR EACH ROW
            EXECUTE FUNCTION bankservices_cash_session_currency_guard()""")
        connection.execute("DROP TRIGGER IF EXISTS trg_cash_movement_currency ON cash_movements")
        connection.execute("""CREATE TRIGGER trg_cash_movement_currency
            BEFORE INSERT OR UPDATE ON cash_movements FOR EACH ROW
            EXECUTE FUNCTION bankservices_check_cash_currency()""")
    else:
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_cash_movement_currency_insert
            BEFORE INSERT ON cash_movements
            WHEN NEW.currency <> (SELECT currency FROM cash_sessions WHERE id=NEW.session_id)
              OR NEW.currency <> (SELECT currency FROM transactions WHERE id=NEW.transaction_id)
            BEGIN SELECT RAISE(ABORT,'Cash movement currency mismatch'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_cash_movement_currency_update
            BEFORE UPDATE OF currency,session_id,transaction_id ON cash_movements
            WHEN NEW.currency <> (SELECT currency FROM cash_sessions WHERE id=NEW.session_id)
              OR NEW.currency <> (SELECT currency FROM transactions WHERE id=NEW.transaction_id)
            BEGIN SELECT RAISE(ABORT,'Cash movement currency mismatch'); END""")
