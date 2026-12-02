"""Read-only operational summary for the administrator portal."""
from __future__ import annotations

from typing import Any

from app.database import managed_connection, DB_BACKEND, date_expression


class AdminOperationsService:
    """Return bounded, non-sensitive operational counters for administrators."""

    def inspect(self) -> dict[str, Any]:
        with managed_connection() as con:
            # Keep each count independent: joins would multiply rows and distort totals.
            counts = {
                "active_users": con.execute("SELECT COUNT(*) FROM users WHERE active=1").fetchone()[0],
                "active_clients": con.execute("SELECT COUNT(*) FROM clients WHERE status='ACTIVE'").fetchone()[0],
                "active_accounts": con.execute("SELECT COUNT(*) FROM accounts WHERE status='ACTIVE'").fetchone()[0],
                "transactions_total": con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
                "pending_approvals": con.execute("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING'").fetchone()[0],
                "audit_events_total": con.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0],
            }
            today_expr = date_expression("created_at")
            counts["transactions_today"] = con.execute(
                f"SELECT COUNT(*) FROM transactions WHERE {today_expr}=CURRENT_DATE" if DB_BACKEND == "postgresql"
                else f"SELECT COUNT(*) FROM transactions WHERE {today_expr}=date('now')"
            ).fetchone()[0]
            counts["audit_events_today"] = con.execute(
                f"SELECT COUNT(*) FROM audit_logs WHERE {today_expr}=CURRENT_DATE" if DB_BACKEND == "postgresql"
                else f"SELECT COUNT(*) FROM audit_logs WHERE {today_expr}=date('now')"
            ).fetchone()[0]
            con.execute("SELECT 1").fetchone()
        return {
            "status": "UP",
            "database": DB_BACKEND,
            "read_only": True,
            "metrics": {key: int(value or 0) for key, value in counts.items()},
        }
