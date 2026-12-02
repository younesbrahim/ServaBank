"""Pre-authorized Advantage collections, retry evidence and full repayment reversals."""
from __future__ import annotations
import re

VERSION = 17
DESCRIPTION = "Advantage collection mandates, retry attempts and immutable repayment reversals"


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {backend}")
    statements = [
        """CREATE TABLE IF NOT EXISTS advantage_collection_mandates (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            client_id INTEGER NOT NULL REFERENCES clients(id),
            source_account_id INTEGER NOT NULL REFERENCES accounts(id),
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','REVOKED','SUSPENDED','EXPIRED')),
            maximum_amount_cents INTEGER NOT NULL CHECK(maximum_amount_cents > 0),
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            consent_version TEXT NOT NULL,
            consent_text_snapshot TEXT NOT NULL,
            consent_hash TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL,
            result_payload TEXT NOT NULL,
            created_by_user_id INTEGER NOT NULL REFERENCES users(id),
            consented_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            revoked_at TEXT,
            revocation_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_advantage_active_mandate_contract ON advantage_collection_mandates(contract_id) WHERE status='ACTIVE'",
        "CREATE INDEX IF NOT EXISTS idx_advantage_mandates_client ON advantage_collection_mandates(client_id,status,created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_mandates_account ON advantage_collection_mandates(source_account_id,status)",
        """CREATE TABLE IF NOT EXISTS advantage_collection_attempts (
            id INTEGER PRIMARY KEY,
            run_reference TEXT NOT NULL,
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            installment_id INTEGER NOT NULL REFERENCES advantage_installments(id),
            mandate_id INTEGER NOT NULL REFERENCES advantage_collection_mandates(id),
            attempt_number INTEGER NOT NULL CHECK(attempt_number BETWEEN 1 AND 4),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            status TEXT NOT NULL CHECK(status IN ('SUCCEEDED','FAILED')),
            failure_code TEXT NOT NULL DEFAULT '',
            failure_message TEXT NOT NULL DEFAULT '',
            retry_after TEXT,
            idempotency_key TEXT NOT NULL UNIQUE,
            servicing_operation_id INTEGER REFERENCES advantage_servicing_operations(id),
            transaction_id INTEGER REFERENCES transactions(id),
            triggered_by_user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(installment_id,attempt_number)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_advantage_collection_attempts_contract ON advantage_collection_attempts(contract_id,created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_collection_attempts_retry ON advantage_collection_attempts(status,retry_after)",
        """CREATE TABLE IF NOT EXISTS advantage_collection_runs (
            id INTEGER PRIMARY KEY,
            run_reference TEXT NOT NULL UNIQUE,
            run_date TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL,
            actor_user_id INTEGER NOT NULL REFERENCES users(id),
            considered_count INTEGER NOT NULL DEFAULT 0 CHECK(considered_count >= 0),
            attempted_count INTEGER NOT NULL DEFAULT 0 CHECK(attempted_count >= 0),
            success_count INTEGER NOT NULL DEFAULT 0 CHECK(success_count >= 0),
            failure_count INTEGER NOT NULL DEFAULT 0 CHECK(failure_count >= 0),
            skipped_count INTEGER NOT NULL DEFAULT 0 CHECK(skipped_count >= 0),
            result_payload TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_repayment_reversals (
            id INTEGER PRIMARY KEY,
            original_operation_id INTEGER NOT NULL UNIQUE REFERENCES advantage_servicing_operations(id),
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            reason TEXT NOT NULL,
            reference TEXT NOT NULL UNIQUE,
            idempotency_key TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL,
            transaction_id INTEGER NOT NULL REFERENCES transactions(id),
            actor_user_id INTEGER NOT NULL REFERENCES users(id),
            result_payload TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS idx_advantage_reversals_contract ON advantage_repayment_reversals(contract_id,created_at DESC)",
        """CREATE TABLE IF NOT EXISTS advantage_repayment_reversal_allocations (
            id INTEGER PRIMARY KEY,
            reversal_id INTEGER NOT NULL REFERENCES advantage_repayment_reversals(id),
            installment_id INTEGER NOT NULL REFERENCES advantage_installments(id),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(reversal_id,installment_id)
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_repayment_reversal_journals (
            id INTEGER PRIMARY KEY,
            reversal_id INTEGER NOT NULL UNIQUE REFERENCES advantage_repayment_reversals(id),
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            reference TEXT NOT NULL UNIQUE,
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_repayment_reversal_entries (
            id INTEGER PRIMARY KEY,
            journal_id INTEGER NOT NULL REFERENCES advantage_repayment_reversal_journals(id),
            account_code TEXT NOT NULL CHECK(account_code IN ('FINANCING_RECEIVABLE','CUSTOMER_DEPOSIT_LIABILITY')),
            side TEXT NOT NULL CHECK(side IN ('DEBIT','CREDIT')),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
    ]
    if backend == "postgresql":
        statements = [s.replace("id INTEGER PRIMARY KEY", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY") for s in statements]
        statements = [re.sub(r"\bINTEGER\b", "BIGINT", s, flags=re.I) for s in statements]
        statements = [re.sub(r"(TEXT(?:\s+NOT NULL)?\s+DEFAULT)\s+CURRENT_TIMESTAMP\b", r"\1 (CURRENT_TIMESTAMP::text)", s, flags=re.I) for s in statements]
    for statement in statements:
        connection.execute(statement)

    append_only = (
        "advantage_collection_attempts",
        "advantage_collection_runs",
        "advantage_repayment_reversals",
        "advantage_repayment_reversal_allocations",
        "advantage_repayment_reversal_journals",
        "advantage_repayment_reversal_entries",
    )
    if backend == "sqlite":
        for table in append_only:
            connection.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_update BEFORE UPDATE ON {table} "
                f"BEGIN SELECT RAISE(ABORT,'Advantage collection and reversal records are append-only'); END"
            )
            connection.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_delete BEFORE DELETE ON {table} "
                f"BEGIN SELECT RAISE(ABORT,'Advantage collection and reversal records are append-only'); END"
            )
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_mandates_no_delete BEFORE DELETE ON advantage_collection_mandates
            BEGIN SELECT RAISE(ABORT,'Advantage collection mandates cannot be deleted; revoke them instead'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_mandates_terms_immutable BEFORE UPDATE ON advantage_collection_mandates
            WHEN OLD.status <> 'ACTIVE'
              OR NEW.status NOT IN ('REVOKED','SUSPENDED','EXPIRED')
              OR NEW.contract_id IS NOT OLD.contract_id
              OR NEW.client_id IS NOT OLD.client_id
              OR NEW.source_account_id IS NOT OLD.source_account_id
              OR NEW.maximum_amount_cents IS NOT OLD.maximum_amount_cents
              OR NEW.currency IS NOT OLD.currency
              OR NEW.consent_version IS NOT OLD.consent_version
              OR NEW.consent_text_snapshot IS NOT OLD.consent_text_snapshot
              OR NEW.consent_hash IS NOT OLD.consent_hash
              OR NEW.idempotency_key IS NOT OLD.idempotency_key
              OR NEW.request_hash IS NOT OLD.request_hash
              OR NEW.result_payload IS NOT OLD.result_payload
              OR NEW.created_by_user_id IS NOT OLD.created_by_user_id
              OR NEW.consented_at IS NOT OLD.consented_at
              OR NEW.expires_at IS NOT OLD.expires_at
              OR NEW.created_at IS NOT OLD.created_at
            BEGIN SELECT RAISE(ABORT,'Advantage mandate terms are immutable; only status revocation is allowed'); END""")
    else:
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_collections_mutation() RETURNS trigger AS $$
            BEGIN RAISE EXCEPTION 'Advantage collection and reversal records are append-only'; END; $$ LANGUAGE plpgsql""")
        for table in append_only:
            trigger = f"trg_{table}_no_mutation"
            connection.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            connection.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_advantage_collections_mutation()")
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_mandate_delete() RETURNS trigger AS $$
            BEGIN RAISE EXCEPTION 'Advantage collection mandates cannot be deleted; revoke them instead'; END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_mandates_no_delete ON advantage_collection_mandates")
        connection.execute("CREATE TRIGGER trg_advantage_mandates_no_delete BEFORE DELETE ON advantage_collection_mandates FOR EACH ROW EXECUTE FUNCTION reject_advantage_mandate_delete()")
        connection.execute("""CREATE OR REPLACE FUNCTION guard_advantage_mandate_update() RETURNS trigger AS $$
            BEGIN
              IF OLD.status <> 'ACTIVE' OR NEW.status NOT IN ('REVOKED','SUSPENDED','EXPIRED')
                 OR NEW.contract_id IS DISTINCT FROM OLD.contract_id
                 OR NEW.client_id IS DISTINCT FROM OLD.client_id
                 OR NEW.source_account_id IS DISTINCT FROM OLD.source_account_id
                 OR NEW.maximum_amount_cents IS DISTINCT FROM OLD.maximum_amount_cents
                 OR NEW.currency IS DISTINCT FROM OLD.currency
                 OR NEW.consent_version IS DISTINCT FROM OLD.consent_version
                 OR NEW.consent_text_snapshot IS DISTINCT FROM OLD.consent_text_snapshot
                 OR NEW.consent_hash IS DISTINCT FROM OLD.consent_hash
                 OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
                 OR NEW.request_hash IS DISTINCT FROM OLD.request_hash
                 OR NEW.result_payload IS DISTINCT FROM OLD.result_payload
                 OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id
                 OR NEW.consented_at IS DISTINCT FROM OLD.consented_at
                 OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
                 OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Advantage mandate terms are immutable; only status revocation is allowed';
              END IF;
              RETURN NEW;
            END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_mandates_terms_immutable ON advantage_collection_mandates")
        connection.execute("CREATE TRIGGER trg_advantage_mandates_terms_immutable BEFORE UPDATE ON advantage_collection_mandates FOR EACH ROW EXECUTE FUNCTION guard_advantage_mandate_update()")
