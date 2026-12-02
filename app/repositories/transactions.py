"""Transaction persistence helpers for idempotency and safe retries."""
from __future__ import annotations

from app.database import DB_BACKEND


def lock_idempotency_key(con, key: str) -> None:
    """Serialize requests sharing an idempotency key for the transaction lifetime."""
    if DB_BACKEND == "postgresql":
        con.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (key,))


def find_completed_by_key(con, key: str):
    return con.execute(
        "SELECT id,reference,request_hash,created_by FROM transactions WHERE idempotency_key=?", (key,)
    ).fetchone()


def find_approval_by_key(con, key: str):
    return con.execute(
        "SELECT id,reference,request_hash,status,transaction_id,requested_by FROM approval_requests WHERE idempotency_key=?",
        (key,),
    ).fetchone()
