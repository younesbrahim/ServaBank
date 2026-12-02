"""Small, explicit migration runner compatible with both project DB adapters.

Versions 1 and 2 are the historical bootstrap migrations in app.database.init_db.
New incremental changes live as immutable modules under versions/.
"""
from __future__ import annotations

from app.migrations.versions import (
    v0003_query_performance_indexes,
    v0004_operations_and_customer_experience,
    v0005_multi_currency,
    v0006_identity_resilience_cards,
    v0007_audit_hash_chain,
    v0008_security_monitoring_indexes,
    v0009_digital_banking_controls,
    v0010_immutable_ledger,
    v0011_customer_history_indexes,
    v0012_mobile_devices_and_support_threads,
    v0013_support_assignment_sla,
    v0014_advantage_financing,
    v0015_advantage_loan_servicing,
    v0016_advantage_statement_reconciliation,
    v0017_advantage_collections_and_reversals,
    v0018_advantage_automated_operations,
    v0019_remove_external_identity_links,
    v0020_currency_catalog,
    v0021_remove_device_push_delivery,
)

MIGRATIONS = (
    v0003_query_performance_indexes,
    v0004_operations_and_customer_experience,
    v0005_multi_currency,
    v0006_identity_resilience_cards,
    v0007_audit_hash_chain,
    v0008_security_monitoring_indexes,
    v0009_digital_banking_controls,
    v0010_immutable_ledger,
    v0011_customer_history_indexes,
    v0012_mobile_devices_and_support_threads,
    v0013_support_assignment_sla,
    v0014_advantage_financing,
    v0015_advantage_loan_servicing,
    v0016_advantage_statement_reconciliation,
    v0017_advantage_collections_and_reversals,
    v0018_advantage_automated_operations,
    v0019_remove_external_identity_links,
    v0020_currency_catalog,
    v0021_remove_device_push_delivery,
)


def apply_migrations(connection, *, backend: str) -> list[int]:
    """Apply unapplied incremental migrations and return newly applied versions.

    The caller is responsible for serializing PostgreSQL startup migration runs
    with a session advisory lock. Each migration and its marker are committed
    together, so a failed migration can be retried cleanly.
    """
    if backend == "postgresql":
        connection.execute(
            "CREATE TABLE IF NOT EXISTS bank_schema_migrations "
            "(version BIGINT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        marker_insert = "INSERT INTO bank_schema_migrations(version) VALUES(?) ON CONFLICT(version) DO NOTHING"
    elif backend == "sqlite":
        connection.execute(
            "CREATE TABLE IF NOT EXISTS bank_schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        marker_insert = "INSERT OR IGNORE INTO bank_schema_migrations(version) VALUES(?)"
        # The legacy SQLite bootstrap creates the complete schema before this
        # runner is called. Mark its historical baseline for a consistent ledger.
        connection.execute(marker_insert, (1,))
        connection.execute(marker_insert, (2,))
    else:
        raise ValueError(f"Unsupported database backend: {backend}")

    newly_applied: list[int] = []
    for migration in MIGRATIONS:
        version = migration.VERSION
        exists = connection.execute(
            "SELECT 1 FROM bank_schema_migrations WHERE version=?", (version,)
        ).fetchone()
        if exists:
            continue
        connection.execute("BEGIN")
        try:
            migration.upgrade(connection, backend=backend)
            connection.execute(marker_insert, (version,))
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        newly_applied.append(version)
    return newly_applied
