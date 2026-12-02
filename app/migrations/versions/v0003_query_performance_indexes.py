"""Add indexes for high-volume operational and reporting queries.

All statements are transactional and use IF NOT EXISTS so the migration can be
safely retried after an interrupted deployment.
"""

VERSION = 3
DESCRIPTION = "Operational, audit, notification and reporting indexes"


def upgrade(connection, backend: str = "sqlite") -> None:
    statements = (
        "CREATE INDEX IF NOT EXISTS idx_audit_user_created ON audit_logs(user_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_audit_action_created ON audit_logs(action, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_audit_entity_created ON audit_logs(entity_type, entity_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_transactions_status_created ON transactions(status, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_transactions_creator_created ON transactions(created_by, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user_read_id ON notifications(user_id, read_at, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_clients_branch_customer ON clients(branch_id, customer_number)",
        "CREATE INDEX IF NOT EXISTS idx_accounts_branch_status ON accounts(branch_id, status)",
    )
    for statement in statements:
        connection.execute(statement)
