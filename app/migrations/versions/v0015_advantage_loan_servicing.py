"""SEREVA Advantage loan servicing: funding, repayments and immutable subledger."""
from __future__ import annotations

import re

VERSION = 15
DESCRIPTION = "Advantage down-payment confirmation, merchant disbursement and repayment subledger"


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {backend}")

    if backend == "sqlite":
        columns = {row[1] for row in connection.execute("PRAGMA table_info(advantage_contracts)").fetchall()}
    else:
        columns = {row["column_name"] for row in connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='advantage_contracts'"
        ).fetchall()}
    additions = {
        "servicing_status": "TEXT NOT NULL DEFAULT 'READY_TO_DISBURSE' CHECK(servicing_status IN ('AWAITING_DOWN_PAYMENT','READY_TO_DISBURSE','ACTIVE','PAID','DEFAULTED','CANCELLED'))",
        "down_payment_confirmed_at": "TEXT",
        "down_payment_reference": "TEXT",
        "disbursed_at": "TEXT",
        "disbursement_reference": "TEXT",
    }
    for name, ddl in additions.items():
        if name not in columns:
            connection.execute(f"ALTER TABLE advantage_contracts ADD COLUMN {name} {ddl}")

    connection.execute("UPDATE advantage_contracts SET servicing_status='AWAITING_DOWN_PAYMENT' WHERE status='PENDING_DOWN_PAYMENT'")
    connection.execute("UPDATE advantage_contracts SET servicing_status='PAID' WHERE status='PAID'")
    connection.execute("UPDATE advantage_contracts SET servicing_status='DEFAULTED' WHERE status='DEFAULTED'")
    connection.execute("UPDATE advantage_contracts SET servicing_status='CANCELLED' WHERE status='CANCELLED'")

    statements = [
        """CREATE TABLE IF NOT EXISTS advantage_servicing_operations (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            operation_type TEXT NOT NULL CHECK(operation_type IN ('DOWN_PAYMENT_CONFIRMATION','DISBURSEMENT','REPAYMENT','EARLY_SETTLEMENT')),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            reference TEXT NOT NULL UNIQUE,
            external_reference TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL,
            source_account_id INTEGER REFERENCES accounts(id),
            actor_user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_servicing_results (
            id INTEGER PRIMARY KEY,
            operation_id INTEGER NOT NULL UNIQUE REFERENCES advantage_servicing_operations(id),
            result_payload TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_servicing_journals (
            id INTEGER PRIMARY KEY,
            operation_id INTEGER NOT NULL UNIQUE REFERENCES advantage_servicing_operations(id),
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            reference TEXT NOT NULL UNIQUE,
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_servicing_entries (
            id INTEGER PRIMARY KEY,
            journal_id INTEGER NOT NULL REFERENCES advantage_servicing_journals(id),
            account_code TEXT NOT NULL CHECK(account_code IN ('FINANCING_RECEIVABLE','BANK_SETTLEMENT_ASSET','CUSTOMER_DEPOSIT_LIABILITY')),
            side TEXT NOT NULL CHECK(side IN ('DEBIT','CREDIT')),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_repayment_allocations (
            id INTEGER PRIMARY KEY,
            operation_id INTEGER NOT NULL REFERENCES advantage_servicing_operations(id),
            installment_id INTEGER NOT NULL REFERENCES advantage_installments(id),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(operation_id,installment_id)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_advantage_servicing_contract ON advantage_servicing_operations(contract_id,created_at DESC,id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_servicing_external_reference ON advantage_servicing_operations(external_reference)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_advantage_servicing_external_reference ON advantage_servicing_operations(external_reference) WHERE external_reference <> ''",
        "CREATE INDEX IF NOT EXISTS idx_advantage_repayment_allocations_installment ON advantage_repayment_allocations(installment_id,id)",
    ]
    if backend == "postgresql":
        statements = [s.replace("id INTEGER PRIMARY KEY", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY") for s in statements]
        statements = [re.sub(r"\bINTEGER\b", "BIGINT", s, flags=re.I) for s in statements]
        statements = [re.sub(r"(TEXT(?:\s+NOT NULL)?\s+DEFAULT)\s+CURRENT_TIMESTAMP\b", r"\1 (CURRENT_TIMESTAMP::text)", s, flags=re.I) for s in statements]
    for statement in statements:
        connection.execute(statement)

    if backend == "sqlite":

        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_results_no_update BEFORE UPDATE ON advantage_servicing_results BEGIN SELECT RAISE(ABORT,'Advantage servicing results are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_results_no_delete BEFORE DELETE ON advantage_servicing_results BEGIN SELECT RAISE(ABORT,'Advantage servicing results are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_operations_no_update BEFORE UPDATE ON advantage_servicing_operations BEGIN SELECT RAISE(ABORT,'Advantage servicing operations are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_operations_no_delete BEFORE DELETE ON advantage_servicing_operations BEGIN SELECT RAISE(ABORT,'Advantage servicing operations are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_entries_no_update BEFORE UPDATE ON advantage_servicing_entries BEGIN SELECT RAISE(ABORT,'Advantage servicing entries are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_entries_no_delete BEFORE DELETE ON advantage_servicing_entries BEGIN SELECT RAISE(ABORT,'Advantage servicing entries are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_journals_no_update BEFORE UPDATE ON advantage_servicing_journals BEGIN SELECT RAISE(ABORT,'Advantage servicing journals are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_servicing_journals_no_delete BEFORE DELETE ON advantage_servicing_journals BEGIN SELECT RAISE(ABORT,'Advantage servicing journals are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_repayment_allocations_no_update BEFORE UPDATE ON advantage_repayment_allocations BEGIN SELECT RAISE(ABORT,'Advantage repayment allocations are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_repayment_allocations_no_delete BEFORE DELETE ON advantage_repayment_allocations BEGIN SELECT RAISE(ABORT,'Advantage repayment allocations are append-only'); END""")
    else:
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_servicing_ledger_mutation() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Advantage servicing ledger is append-only'; END; $$ LANGUAGE plpgsql""")
        for table in ("advantage_servicing_results", "advantage_servicing_operations", "advantage_servicing_entries", "advantage_servicing_journals", "advantage_repayment_allocations"):
            trigger = f"trg_{table}_no_mutation"
            connection.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            connection.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_advantage_servicing_ledger_mutation()")
