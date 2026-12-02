"""Client-management business rules and transactional persistence."""
from __future__ import annotations

import sqlite3
import secrets
from typing import Any, Callable

from app.database import managed_connection, transaction
from app.services.errors import ClientServiceError


class ClientService:
    def __init__(self, *, audit: Callable, password_hasher: Callable):
        self.audit = audit
        self.password_hasher = password_hasher

    @staticmethod
    def _assert_branch_access(user: dict, client) -> None:
        if user.get("role") != "ADMIN" and client["branch_id"] != user.get("branch_id"):
            raise ClientServiceError(403, "Accès interdit: client appartenant à une autre agence")

    @staticmethod
    def _integrity_conflict(exc: Exception) -> ClientServiceError:
        return ClientServiceError(409, "Email déjà utilisé, identifiant déjà utilisé ou données invalides")

    def list_clients(self, *, user: dict, query: str = "", status: str = "ALL", branch_id: int | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        term = query.strip()[:120]
        sql = (
            "SELECT c.*,"
            "EXISTS(SELECT 1 FROM users cu WHERE cu.client_id=c.id AND cu.role='CUSTOMER') AS has_login,"
            "(SELECT cu.username FROM users cu WHERE cu.client_id=c.id AND cu.role='CUSTOMER' LIMIT 1) AS login_username,"
            "COUNT(a.id) account_count "
            "FROM clients c LEFT JOIN accounts a ON a.client_id=c.id "
            "WHERE (LOWER(c.first_name) LIKE ? OR LOWER(c.last_name) LIKE ? OR LOWER(c.customer_number) LIKE ? OR LOWER(c.email) LIKE ? OR LOWER(c.phone) LIKE ?)"
        )
        args: list[Any] = [f"%{term.lower()}%", f"%{term.lower()}%", f"%{term.lower()}%", f"%{term.lower()}%", f"%{term.lower()}%"]
        if status != "ALL":
            sql += " AND c.status=?"
            args.append(status)
        if user.get("role") != "ADMIN":
            sql += " AND c.branch_id=?"
            args.append(user.get("branch_id"))
        elif branch_id is not None:
            sql += " AND c.branch_id=?"
            args.append(branch_id)
        safe_limit = max(1, min(int(limit), 1000))
        sql += " GROUP BY c.id ORDER BY c.id DESC LIMIT ?"
        args.append(safe_limit)
        with managed_connection() as con:
            rows = con.execute(sql, args).fetchall()
            client_ids = [int(row['id']) for row in rows]
            balances_by_client: dict[int, dict[str, float]] = {client_id: {} for client_id in client_ids}
            if client_ids:
                placeholders = ",".join("?" for _ in client_ids)
                balance_rows = con.execute(
                    f"SELECT client_id,currency,COALESCE(SUM(balance_cents),0) balance_cents "
                    f"FROM accounts WHERE client_id IN ({placeholders}) GROUP BY client_id,currency",
                    client_ids,
                ).fetchall()
                for balance_row in balance_rows:
                    balances_by_client[int(balance_row['client_id'])][balance_row['currency']] = int(balance_row['balance_cents']) / 100
        result = []
        for row in rows:
            item = dict(row)
            balances = balances_by_client.get(int(row['id']), {})
            # Keep the currency breakdown factual: only currencies with an
            # account for this client are returned.
            item['balance'] = balances.get('DZD', 0.0)
            item['balances'] = balances
            result.append(item)
        return result

    def create_client(self, *, body, user: dict) -> dict[str, Any]:
        try:
            with transaction() as con:
                customer_number = "C-" + secrets.token_hex(5).upper()
                cur = con.execute(
                    "INSERT INTO clients(customer_number,first_name,last_name,email,phone,branch_id) "
                    "VALUES(?,?,?,?,?,?)",
                    (customer_number, body.first_name.strip(), body.last_name.strip(),
                     body.email.strip().lower(), body.phone.strip(), user.get("branch_id")),
                )
                self.audit(con, user["id"], "CLIENT_CREATED", "CLIENT", cur.lastrowid, body.email.strip())
                return {"id": cur.lastrowid, "customer_number": customer_number, "message": "Client créé"}
        except sqlite3.IntegrityError as exc:
            raise self._integrity_conflict(exc) from exc

    def create_customer_access(self, *, client_id: int, body, user: dict) -> dict[str, Any]:
        try:
            with transaction() as con:
                client = con.execute(
                    "SELECT id,branch_id,status FROM clients WHERE id=?", (client_id,)
                ).fetchone()
                if not client or client["status"] != "ACTIVE":
                    raise ClientServiceError(404, "Client introuvable ou inactif")
                self._assert_branch_access(user, client)
                if con.execute(
                    "SELECT 1 FROM users WHERE client_id=? AND role='CUSTOMER'", (client_id,)
                ).fetchone():
                    raise ClientServiceError(409, "Ce client possède déjà un accès")
                if con.execute(
                    "SELECT 1 FROM users WHERE username=?", (body.username,)
                ).fetchone():
                    raise ClientServiceError(409, "Cet identifiant est déjà utilisé")
                cur = con.execute(
                    "INSERT INTO users(username,password_hash,role,client_id,branch_id) "
                    "VALUES(?,?,'CUSTOMER',?,?)",
                    (body.username, self.password_hasher(body.password), client_id, client["branch_id"]),
                )
                self.audit(
                    con, user["id"], "CUSTOMER_ACCESS_CREATED", "USER", cur.lastrowid,
                    f"client_id={client_id};username={body.username}",
                )
                return {
                    "id": cur.lastrowid, "username": body.username, "role": "CUSTOMER",
                    "message": "Accès client créé",
                }
        except sqlite3.IntegrityError as exc:
            raise self._integrity_conflict(exc) from exc

    def update_client(self, *, client_id: int, body, user: dict) -> dict[str, str]:
        try:
            with transaction() as con:
                client = con.execute(
                    "SELECT id,branch_id FROM clients WHERE id=?", (client_id,)
                ).fetchone()
                if not client:
                    raise ClientServiceError(404, "Client introuvable")
                self._assert_branch_access(user, client)
                changed = con.execute(
                    "UPDATE clients SET first_name=?,last_name=?,email=?,phone=? WHERE id=?",
                    (body.first_name.strip(), body.last_name.strip(), body.email.strip().lower(),
                     body.phone.strip(), client_id),
                )
                if changed.rowcount != 1:
                    raise ClientServiceError(404, "Client introuvable")
                self.audit(con, user["id"], "CLIENT_UPDATED", "CLIENT", client_id, body.email.strip())
            return {"message": "Client mis à jour"}
        except sqlite3.IntegrityError as exc:
            raise self._integrity_conflict(exc) from exc
