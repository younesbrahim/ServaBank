"""Tamper-evident hash chaining for audit events (not a replacement for off-site WORM storage)."""
from __future__ import annotations
import hashlib
import hmac
from app.database import DB_BACKEND
import json

ZERO_HASH = "0" * 64


def _canonical(row: dict, previous_hash: str) -> bytes:
    payload = {
        "id": int(row["id"]),
        "user_id": int(row["user_id"]) if row.get("user_id") is not None else None,
        "action": str(row["action"]),
        "entity_type": str(row["entity_type"]),
        "entity_id": int(row["entity_id"]) if row.get("entity_id") is not None else None,
        "details": str(row["details"] or ""),
        "created_at": str(row["created_at"]),
        "previous_hash": previous_hash,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def calculate_event_hash(row: dict, previous_hash: str) -> str:
    return hashlib.sha256(_canonical(row, previous_hash)).hexdigest()


def append_audit(con, user_id, action, entity_type, entity_id, details=""):
    """Append an audit event and its chain hash atomically.

    If the caller already owns a transaction, participate in it. Otherwise,
    create a short transaction so the event, hash and chain head cannot split.
    """
    owns_transaction = not bool(getattr(con, "in_transaction", False))
    if owns_transaction:
        con.execute("BEGIN" if DB_BACKEND == "postgresql" else "BEGIN IMMEDIATE")
    try:
        state_sql = "SELECT last_hash FROM audit_chain_state WHERE id=1" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else "")
        state = con.execute(state_sql).fetchone()
        if state is None:
            raise RuntimeError("Audit chain state is missing; refusing to append an unanchored audit event")
        previous_hash = state["last_hash"]
        cur = con.execute(
            "INSERT INTO audit_logs(user_id,action,entity_type,entity_id,details) VALUES(?,?,?,?,?)",
            (user_id, action, entity_type, entity_id, str(details or "")[:500]),
        )
        event_id = cur.lastrowid
        row = con.execute("SELECT id,user_id,action,entity_type,entity_id,details,created_at FROM audit_logs WHERE id=?", (event_id,)).fetchone()
        event_hash = calculate_event_hash(dict(row), previous_hash)
        con.execute("UPDATE audit_logs SET previous_hash=?,event_hash=? WHERE id=?", (previous_hash, event_hash, event_id))
        state_update = con.execute(
            "UPDATE audit_chain_state SET last_event_id=?,last_hash=? WHERE id=1",
            (event_id, event_hash),
        )
        if getattr(state_update, "rowcount", 1) != 1:
            raise RuntimeError("Audit chain state update failed; refusing to commit an unanchored audit event")
        if owns_transaction:
            con.commit()
        return event_id
    except Exception:
        if owns_transaction:
            con.rollback()
        raise


def verify_audit_chain(con, limit: int = 100000) -> dict:
    """Verify the complete chain up to a bounded event count; never mutates data."""
    rows = con.execute(
        "SELECT id,user_id,action,entity_type,entity_id,details,created_at,previous_hash,event_hash "
        "FROM audit_logs ORDER BY id ASC LIMIT ?", (max(1, min(int(limit), 500000)),)
    ).fetchall()
    previous_hash = ZERO_HASH
    checked = 0
    for row in rows:
        item = dict(row)
        stored_previous = item.get("previous_hash")
        stored_hash = item.get("event_hash")
        if stored_previous != previous_hash:
            return {"valid": False, "checked": checked, "first_invalid_event_id": item["id"], "reason": "PREVIOUS_HASH_MISMATCH"}
        expected = calculate_event_hash(item, previous_hash)
        if not stored_hash or not hmac.compare_digest(stored_hash, expected):
            return {"valid": False, "checked": checked, "first_invalid_event_id": item["id"], "reason": "EVENT_HASH_MISMATCH"}
        previous_hash = stored_hash
        checked += 1
    state = con.execute("SELECT last_event_id,last_hash FROM audit_chain_state WHERE id=1").fetchone()
    count_row = con.execute("SELECT COUNT(*) AS event_count FROM audit_logs").fetchone()
    total_events = int(count_row["event_count"] if hasattr(count_row, "keys") else count_row[0])
    if state is None:
        return {"valid": False, "checked": checked, "first_invalid_event_id": None, "reason": "CHAIN_STATE_MISSING"}
    if checked == total_events:
        if (int(state["last_event_id"] or 0) != (int(rows[-1]["id"]) if rows else 0)
                or state["last_hash"] != previous_hash):
            return {"valid": False, "checked": checked, "first_invalid_event_id": None, "reason": "CHAIN_HEAD_MISMATCH"}
    elif checked < total_events:
        return {"valid": False, "checked": checked, "first_invalid_event_id": None, "reason": "VERIFICATION_LIMIT_REACHED"}
    return {"valid": True, "checked": checked, "first_invalid_event_id": None, "reason": None, "head_hash": previous_hash}
