"""Application service for maker-checker transfer approvals.

All review decisions, financial posting, ledger entries, audit events and
notifications are committed in one database transaction.
"""
from __future__ import annotations

import uuid
from typing import Callable, Any

from app.database import transaction, DB_BACKEND
from app.repositories.accounts import lock_accounts
from app.services.errors import ApprovalServiceError
from app.services.ledger import post_ledger


class ApprovalService:
    def __init__(self, *, audit: Callable, notify_client_users: Callable, notify_user: Callable):
        self.audit = audit
        self.notify_client_users = notify_client_users
        self.notify_user = notify_user

    @staticmethod
    def _load_request(con, approval_id: int):
        suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
        row = con.execute(
            "SELECT * FROM approval_requests WHERE id=?" + suffix, (approval_id,)
        ).fetchone()
        if not row:
            raise ApprovalServiceError(404, "Demande introuvable")
        if row["status"] != "PENDING":
            raise ApprovalServiceError(409, "Cette demande a déjà été traitée")
        if row["request_type"] != "TRANSFER":
            raise ApprovalServiceError(409, "Type de demande non pris en charge")
        return row

    @staticmethod
    def _assert_reviewer_allowed(request_row, reviewer: dict, accounts) -> None:
        if request_row["requested_by"] == reviewer["id"]:
            raise ApprovalServiceError(403, "Le demandeur ne peut pas examiner sa propre demande")
        if reviewer["role"] != "ADMIN":
            branch_id = reviewer.get("branch_id")
            if len(accounts) != 2 or any(row["branch_id"] != branch_id for row in accounts):
                raise ApprovalServiceError(403, "Demande appartenant à une autre agence")

    @staticmethod
    def _lock_transfer_accounts(con, request_row):
        if request_row["source_account_id"] == request_row["destination_account_id"]:
            raise ApprovalServiceError(409, "La demande contient deux comptes identiques")
        rows = lock_accounts(
            con, [request_row["source_account_id"], request_row["destination_account_id"]]
        )
        by_id = {row["id"]: row for row in rows}
        if len(by_id) != 2:
            raise ApprovalServiceError(409, "Un des comptes n'existe plus")
        return by_id[request_row["source_account_id"]], by_id[request_row["destination_account_id"]]

    def approve(self, approval_id: int, reviewer: dict) -> dict[str, Any]:
        with transaction() as con:
            request_row = self._load_request(con, approval_id)
            risk = con.execute("SELECT status,reference FROM fraud_alerts WHERE approval_id=? AND status IN ('OPEN','BLOCKED') ORDER BY id DESC LIMIT 1", (approval_id,)).fetchone()
            if risk and risk["status"] == "OPEN":
                raise ApprovalServiceError(409, "Virement suspendu: une alerte de risque doit être examinée avant approbation")
            if risk and risk["status"] == "BLOCKED":
                raise ApprovalServiceError(409, "Virement bloqué après examen de risque")
            src, dst = self._lock_transfer_accounts(con, request_row)
            self._assert_reviewer_allowed(request_row, reviewer, [src, dst])

            cents = request_row["amount_cents"]
            if not isinstance(cents, int) or isinstance(cents, bool) or cents <= 0:
                raise ApprovalServiceError(409, "Montant de demande invalide")
            if src["status"] != "ACTIVE" or dst["status"] != "ACTIVE":
                raise ApprovalServiceError(409, "Un des comptes n'est plus actif")
            if src["branch_id"] != dst["branch_id"]:
                raise ApprovalServiceError(409, "Les comptes appartiennent à des agences différentes")
            if src["currency"] != dst["currency"]:
                raise ApprovalServiceError(409, "Les devises des comptes sont différentes")
            if src["balance_cents"] < cents:
                raise ApprovalServiceError(409, "Solde devenu insuffisant; demande non exécutée")

            # Keep the financial invariants in the UPDATE predicates as a final
            # guard, even though PostgreSQL rows were already locked above.
            # If either side cannot be changed, raising here rolls back both
            # account writes and leaves the approval request pending.
            debited = con.execute(
                "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 "
                "WHERE id=? AND status='ACTIVE' AND balance_cents>=?",
                (cents, src["id"], cents),
            )
            if debited.rowcount != 1:
                raise ApprovalServiceError(409, "Solde devenu insuffisant ou compte source non actif")
            credited = con.execute(
                "UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 "
                "WHERE id=? AND status='ACTIVE'",
                (cents, dst["id"]),
            )
            if credited.rowcount != 1:
                raise ApprovalServiceError(409, "Compte destinataire non actif; transfert annulé")
            reference = "TX-" + uuid.uuid4().hex[:12].upper()
            cur = con.execute(
                "INSERT INTO transactions(reference,transaction_type,source_account_id,destination_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    reference, "TRANSFER", src["id"], dst["id"], cents, "COMPLETED",
                    request_row["description"], request_row["idempotency_key"],
                    request_row["request_hash"], request_row["requested_by"],
                ),
            )
            transaction_id = cur.lastrowid
            post_ledger(con, transaction_id, [
                (src["id"], "CUSTOMER_LIABILITY", "DEBIT", cents),
                (dst["id"], "CUSTOMER_LIABILITY", "CREDIT", cents),
            ])
            changed = con.execute(
                "UPDATE approval_requests SET status='APPROVED',reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP,transaction_id=? WHERE id=? AND status='PENDING'",
                (reviewer["id"], transaction_id, approval_id),
            )
            if changed.rowcount != 1:
                raise ApprovalServiceError(409, "تمت معالجة الطلب بواسطة مستخدم آخر")

            self.audit(con, reviewer["id"], "TRANSFER_APPROVED", "APPROVAL_REQUEST", approval_id, reference)
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (reviewer["id"], "TRANSFER_APPROVED", "HIGH", f"reference={reference};request_id={approval_id}"))
            self.notify_client_users(
                con, src["client_id"], "TRANSACTION", "Virement exécuté",
                f'Virement sortant de {cents / 100:.2f} {src["currency"]} · référence {reference}.',
                "TRANSACTION", transaction_id,
            )
            self.notify_client_users(
                con, dst["client_id"], "TRANSACTION", "Virement reçu",
                f'Virement entrant de {cents / 100:.2f} {dst["currency"]} · référence {reference}.',
                "TRANSACTION", transaction_id,
            )
            self.notify_user(
                con, request_row["requested_by"], "APPROVAL", "Virement approuvé",
                f"Votre demande {request_row['reference']} a été approuvée et exécutée.",
                "APPROVAL_REQUEST", approval_id,
            )
            return {"id": transaction_id, "reference": reference, "message": "Virement approuvé et exécuté"}

    def reject(self, approval_id: int, reviewer: dict) -> dict[str, Any]:
        with transaction() as con:
            request_row = self._load_request(con, approval_id)
            accounts = con.execute(
                "SELECT id,branch_id FROM accounts WHERE id IN (?,?)",
                (request_row["source_account_id"], request_row["destination_account_id"]),
            ).fetchall()
            self._assert_reviewer_allowed(request_row, reviewer, accounts)
            changed = con.execute(
                "UPDATE approval_requests SET status='REJECTED',reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND status='PENDING'",
                (reviewer["id"], approval_id),
            )
            if changed.rowcount != 1:
                raise ApprovalServiceError(409, "تمت معالجة الطلب بواسطة مستخدم آخر")
            self.audit(con, reviewer["id"], "TRANSFER_REJECTED", "APPROVAL_REQUEST", approval_id, request_row["reference"])
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (reviewer["id"], "TRANSFER_REJECTED", "WARNING", f"reference={request_row['reference']};request_id={approval_id}"))
            self.notify_user(
                con, request_row["requested_by"], "APPROVAL", "Demande de virement refusée",
                f"Votre demande {request_row['reference']} a été refusée. Aucun mouvement financier n'a été effectué.",
                "APPROVAL_REQUEST", approval_id,
            )
            return {"message": "Demande rejetée; aucun mouvement financier effectué"}

    def list_requests(self, status: str, reviewer: dict) -> list[dict[str, Any]]:
        if status not in ("PENDING", "APPROVED", "REJECTED", "ALL"):
            raise ApprovalServiceError(400, "Filtre de statut invalide")
        sql = (
            "SELECT r.*,s.account_number source_number,d.account_number destination_number,"
            "u.username requester,m.username reviewer FROM approval_requests r "
            "JOIN accounts s ON s.id=r.source_account_id "
            "JOIN accounts d ON d.id=r.destination_account_id "
            "JOIN users u ON u.id=r.requested_by LEFT JOIN users m ON m.id=r.reviewed_by"
        )
        clauses: list[str] = []
        args: list[Any] = []
        if status != "ALL":
            clauses.append("r.status=?")
            args.append(status)
        if reviewer["role"] != "ADMIN":
            clauses.append("s.branch_id=? AND d.branch_id=?")
            args.extend([reviewer.get("branch_id"), reviewer.get("branch_id")])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        with transaction(immediate=False) as con:
            rows = con.execute(sql + " ORDER BY r.id DESC LIMIT 250", args).fetchall()
            return [dict(row, amount=row["amount_cents"] / 100) for row in rows]
