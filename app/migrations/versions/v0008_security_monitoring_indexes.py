"""Indexes supporting bounded administrator security-monitoring queries."""

VERSION = 8
DESCRIPTION = "Security event and lockout monitoring indexes"


def upgrade(connection, backend: str | None = None) -> None:
    if backend is None:
        from app.database import DB_BACKEND
        backend = DB_BACKEND
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {backend}")

    statements = (
        "CREATE INDEX IF NOT EXISTS idx_security_events_type_created "
        "ON security_events(event_type, created_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_security_events_source_type_created "
        "ON security_events(source_ip, event_type, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_security_events_severity_created "
        "ON security_events(severity, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_locked_until "
        "ON login_attempts(locked_until)",
    )
    for statement in statements:
        connection.execute(statement)
