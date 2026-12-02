"""Add focused indexes for customer history and session lookup patterns.

Only additive indexes are created. No row data is changed or removed. PostgreSQL
creates these indexes inside the normal migration transaction; for very large
production tables use a separately reviewed CONCURRENTLY rollout instead.
"""

VERSION = 11
DESCRIPTION = "Customer history and active-session indexes"


def upgrade(connection, backend: str = "sqlite") -> None:
    statements = (
        "CREATE INDEX IF NOT EXISTS idx_approval_requested_by_id ON approval_requests(requested_by, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_approval_status_id ON approval_requests(status, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_transactions_source_id ON transactions(source_account_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_transactions_destination_id ON transactions(destination_account_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_ledger_transaction_id ON ledger_entries(transaction_id, id)",
        "CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_active ON auth_sessions(user_id, revoked_at, created_at DESC)",
    )
    for statement in statements:
        connection.execute(statement)
