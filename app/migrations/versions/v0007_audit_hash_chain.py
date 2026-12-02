"""Add a tamper-evident hash chain to existing and future audit events."""
from app.services.audit_chain import ZERO_HASH, calculate_event_hash

VERSION = 7
DESCRIPTION = "Tamper-evident audit event hash chain"


def upgrade(connection, backend: str | None = None) -> None:
    if backend is None:
        from app.database import DB_BACKEND
        backend = DB_BACKEND
    if backend == "postgresql":
        connection.execute("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS previous_hash TEXT")
        connection.execute("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS event_hash TEXT")
        connection.execute("CREATE TABLE IF NOT EXISTS audit_chain_state (id INTEGER PRIMARY KEY CHECK(id=1), last_event_id BIGINT NOT NULL DEFAULT 0, last_hash TEXT NOT NULL)")
    elif backend == "sqlite":
        columns = {r["name"] for r in connection.execute("PRAGMA table_info(audit_logs)").fetchall()}
        if "previous_hash" not in columns:
            connection.execute("ALTER TABLE audit_logs ADD COLUMN previous_hash TEXT")
        if "event_hash" not in columns:
            connection.execute("ALTER TABLE audit_logs ADD COLUMN event_hash TEXT")
        connection.execute("CREATE TABLE IF NOT EXISTS audit_chain_state (id INTEGER PRIMARY KEY CHECK(id=1), last_event_id INTEGER NOT NULL DEFAULT 0, last_hash TEXT NOT NULL)")
    else:
        raise ValueError(f"Unsupported database backend: {backend}")

    state = connection.execute("SELECT id FROM audit_chain_state WHERE id=1").fetchone()
    if state:
        return
    previous_hash = ZERO_HASH
    last_id = 0
    rows = connection.execute("SELECT id,user_id,action,entity_type,entity_id,details,created_at FROM audit_logs ORDER BY id ASC").fetchall()
    for row in rows:
        item = dict(row)
        event_hash = calculate_event_hash(item, previous_hash)
        connection.execute("UPDATE audit_logs SET previous_hash=?,event_hash=? WHERE id=?", (previous_hash, event_hash, item["id"]))
        previous_hash = event_hash
        last_id = int(item["id"])
    connection.execute("INSERT INTO audit_chain_state(id,last_event_id,last_hash) VALUES(1,?,?)", (last_id, previous_hash))
