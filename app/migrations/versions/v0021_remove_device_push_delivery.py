"""Remove retired native-app device registration and external push queue tables."""

VERSION = 21
DESCRIPTION = "Remove obsolete native application device delivery tables"


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {backend}")
    # The outbox references notifications, so drop it before device tokens.
    connection.execute("DROP TABLE IF EXISTS push_notification_outbox")
    connection.execute("DROP TABLE IF EXISTS user_push_tokens")
