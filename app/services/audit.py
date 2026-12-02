"""Audit search service with date validation and branch-level visibility."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.database import managed_connection, date_expression
from app.services.errors import AuditServiceError


class AuditService:
    """Query audit events without exposing cross-branch records to managers."""

    @staticmethod
    def _validate_date(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except (TypeError, ValueError):
            raise AuditServiceError(400, "Les dates doivent respecter YYYY-MM-DD")
        return value

    def search(
        self,
        *,
        user: dict,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
        entity_type: str | None = None,
        q: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100 or offset < 0:
            raise AuditServiceError(400, "Paramètres de pagination invalides")

        start = self._validate_date(date_from)
        end = self._validate_date(date_to)
        if start and end and start > end:
            raise AuditServiceError(400, "La date de début doit précéder ou égaler la date de fin")

        filters: list[str] = []
        args: list[Any] = []
        if user["role"] != "ADMIN":
            branch = user.get("branch_id")
            filters.append(
                "(a.user_id IN (SELECT id FROM users WHERE branch_id=?) OR "
                "(a.entity_type='ACCOUNT' AND a.entity_id IN (SELECT id FROM accounts WHERE branch_id=?)) OR "
                "(a.entity_type='CLIENT' AND a.entity_id IN (SELECT id FROM clients WHERE branch_id=?)))"
            )
            args.extend([branch, branch, branch])
        if action:
            filters.append("a.action=?")
            args.append(action.strip()[:80])
        if entity_type:
            filters.append("a.entity_type=?")
            args.append(entity_type.strip().upper()[:40])
        if q:
            term = f"%{q.strip()[:120]}%"
            filters.append("(COALESCE(u.username,'') LIKE ? OR a.details LIKE ? OR a.action LIKE ? OR a.entity_type LIKE ?)")
            args.extend([term, term, term, term])
        date_expr = date_expression("a.created_at")
        if start:
            filters.append(f"{date_expr} >= ?")
            args.append(start)
        if end:
            filters.append(f"{date_expr} <= ?")
            args.append(end)

        where = " WHERE " + " AND ".join(filters) if filters else ""
        with managed_connection() as con:
            total = con.execute(
                "SELECT COUNT(*) FROM audit_logs a LEFT JOIN users u ON u.id=a.user_id" + where,
                args,
            ).fetchone()[0]
            rows = con.execute(
                "SELECT a.*,u.username FROM audit_logs a LEFT JOIN users u ON u.id=a.user_id" +
                where + " ORDER BY a.id DESC LIMIT ? OFFSET ?",
                args + [limit, offset],
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}
