"""Account persistence operations, including deterministic row locking."""
from __future__ import annotations

from app.database import DB_BACKEND


def lock_account(con, account_id: int):
    """Fetch one account under a write lock where the database supports it."""
    suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
    return con.execute("SELECT * FROM accounts WHERE id=?" + suffix, (account_id,)).fetchone()


def lock_accounts(con, account_ids):
    """Lock multiple accounts in sorted ID order to reduce deadlock risk."""
    ids = sorted(set(int(value) for value in account_ids))
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
    return con.execute(
        f"SELECT * FROM accounts WHERE id IN ({placeholders}) ORDER BY id{suffix}", ids
    ).fetchall()
