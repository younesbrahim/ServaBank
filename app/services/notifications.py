"""Private in-app notification operations and persistence helpers."""
from __future__ import annotations

from typing import Any, Iterable

from app.database import managed_connection, transaction
from app.services.errors import NotificationServiceError


class NotificationService:
    """Keep notifications in the same transaction as the event they describe."""

    @staticmethod
    def create(con, user_id, category, title, message, entity_type="", entity_id=None) -> None:
        if user_id is None:
            return
        con.execute(
            "INSERT INTO notifications(user_id,category,title,message,entity_type,entity_id) "
            "VALUES(?,?,?,?,?,?)",
            (user_id, str(category)[:30], str(title)[:120], str(message)[:500], str(entity_type)[:40], entity_id),
        )

    def create_for_client(self, con, client_id, category, title, message, entity_type="", entity_id=None) -> None:
        rows = con.execute(
            "SELECT id FROM users WHERE client_id=? AND active=1", (client_id,)
        ).fetchall()
        for row in rows:
            self.create(con, row["id"], category, title, message, entity_type, entity_id)

    def create_for_staff_roles(
        self, con, roles: Iterable[str], category, title, message,
        branch_id=None, entity_type="", entity_id=None,
    ) -> None:
        roles = tuple(roles)
        if not roles:
            return
        placeholders = ",".join("?" for _ in roles)
        sql = f"SELECT id FROM users WHERE active=1 AND role IN ({placeholders})"
        args: list[Any] = list(roles)
        if branch_id is not None:
            sql += " AND branch_id=?"
            args.append(branch_id)
        rows = con.execute(sql, args).fetchall()
        for row in rows:
            self.create(con, row["id"], category, title, message, entity_type, entity_id)

    def list_for_user(self, user_id: int, *, unread_only: bool = False, limit: int = 50) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise NotificationServiceError(400, "Limite de notifications invalide")
        where = "user_id=?" + (" AND read_at IS NULL" if unread_only else "")
        with managed_connection() as con:
            rows = con.execute(
                "SELECT id,category,title,message,entity_type,entity_id,read_at,created_at "
                f"FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            unread = con.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL", (user_id,)
            ).fetchone()[0]
        return {"items": [dict(row) for row in rows], "unread_count": unread}

    @staticmethod
    def mark_read(user_id: int, notification_id: int) -> dict[str, str]:
        if notification_id <= 0:
            raise NotificationServiceError(404, "Notification introuvable")
        with transaction() as con:
            changed = con.execute(
                "UPDATE notifications SET read_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",
                (notification_id, user_id),
            )
            if changed.rowcount != 1:
                raise NotificationServiceError(404, "Notification introuvable")
        return {"message": "Notification marquée comme lue"}

    @staticmethod
    def mark_all_read(user_id: int) -> dict[str, int]:
        with transaction() as con:
            changed = con.execute(
                "UPDATE notifications SET read_at=CURRENT_TIMESTAMP "
                "WHERE user_id=? AND read_at IS NULL", (user_id,),
            )
        return {"updated": changed.rowcount}
