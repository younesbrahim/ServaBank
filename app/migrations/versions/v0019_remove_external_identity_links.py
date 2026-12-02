"""Remove retired third-party identity link data from user records."""
from __future__ import annotations

VERSION = 19
DESCRIPTION = "Remove retired external sign-in identity links"


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend == "postgresql":
        connection.execute("DROP INDEX IF EXISTS idx_users_google_sub")
        connection.execute("ALTER TABLE users DROP COLUMN IF EXISTS google_sub")
        return
    if backend == "sqlite":
        connection.execute("DROP INDEX IF EXISTS idx_users_google_sub")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)").fetchall()}
        if "google_sub" in columns:
            connection.execute("ALTER TABLE users DROP COLUMN google_sub")
        return
    raise ValueError(f"Unsupported database backend: {backend}")
