"""Application service for deposit, withdrawal and transfer workflows.

This module contains no FastAPI imports. It owns the atomic financial workflows
and receives notification/audit writers as collaborators so those records are
committed in the same database transaction as balances and ledger entries.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import uuid
from typing import Callable, Any

from app.database import transaction
from app.services.errors import TransactionServiceError
from app.logic import verifierMontant
from app.repositories.accounts import lock_account, lock_accounts
from app.repositories.transactions import (
    lock_idempotency_key,
    find_completed_by_key,
    find_approval_by_key,
)
from app.services.ledger import post_ledger
from app.services.cash import register_cash_movement


@dataclass(frozen=True)
class OperationResult:
    payload: dict[str, Any]
    status_code: int = 200


class TransactionService:
    def __init__(
        self,
        *,
        audit: Callable,
        notify_client_users: Callable,
        notify_staff_roles: Callable,
        notify_user: Callable,
        approval_threshold_cents: int,
    ):
        self.audit = audit
        self.notify_client_users = notify_client_users
        self.notify_staff_roles = notify_staff_roles
        self.notify_user = notify_user
        self.approval_threshold_cents = int(approval_threshold_cents)

    @staticmethod
    def _money_to_cents(value: str) -> int:
        try:
            amount = Decimal(value)
        except (InvalidOperation, TypeError, ValueError):
            raise TransactionServiceError(400, "Montant invalide")
        if not amount.is_finite() or not verifierMontant(amount):
            raise TransactionServiceError(
                400,
                "Le montant doit être positif, fini et comporter au maximum deux décimales",
            )
        return int(amount * 100)

    @staticmethod
    def _fingerprint(kind: str, body, cents: int) -> str:
        raw = "|".join([
            kind,
            str(body.source_account_id),
            str(body.destination_account_id or ""),
            str(cents),
            body.description.strip(),
        ])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _assert_branch_access(user: dict, account) -> None:
        if user["role"] not in ("ADMIN", "CUSTOMER") and account["branch_id"] != user.get("branch_id"):
            raise TransactionServiceError(403, "Accès interdit: compte appartenant à une autre agence")

    @staticmethod
    def _same_branch_and_currency(src, dst) -> None:
        if src["branch_id"] != dst["branch_id"]:
            raise TransactionServiceError(409, "Virement inter-agences non activé")
        if src["currency"] != dst["currency"]:
            raise TransactionServiceError(400, "Les devises doivent être identiques")
        if src["status"] != "ACTIVE" or dst["status"] != "ACTIVE":
            raise TransactionServiceError(400, "Un des comptes n'est pas actif")

    @staticmethod
    def _idempotency_key(body) -> str:
        return body.idempotency_key or str(uuid.uuid4())

    @staticmethod
    def _ensure_same_actor(existing, user_id: int, actor_field: str) -> None:
        # Idempotency keys are globally unique in the database. A replay by a
        # different principal must never disclose another user's transaction
        # reference or approval state, even when the request body is identical.
        if existing[actor_field] != user_id:
            raise TransactionServiceError(409, "Clé d'idempotence déjà utilisée par un autre utilisateur")

    @staticmethod
    def _ensure_matching_fingerprint(existing, fingerprint: str) -> None:
        if existing["request_hash"] != fingerprint:
            raise TransactionServiceError(409, "Clé d'idempotence déjà utilisée pour une autre requête")

    def deposit(self, body, user: dict) -> OperationResult:
        cents = self._money_to_cents(body.amount)
        key = self._idempotency_key(body)
        fingerprint = self._fingerprint("DEPOSIT", body, cents)
        with transaction() as con:
            lock_idempotency_key(con, key)
            old = find_completed_by_key(con, key)
            if old:
                self._ensure_same_actor(old, user["id"], "created_by")
                self._ensure_matching_fingerprint(old, fingerprint)
                return OperationResult({"id": old["id"], "reference": old["reference"], "message": "Requête déjà traitée"})
            account = lock_account(con, body.source_account_id)
            if not account:
                raise TransactionServiceError(404, "Compte introuvable")
            self._assert_branch_access(user, account)
            if account["status"] != "ACTIVE":
                raise TransactionServiceError(400, "Compte non actif")
            con.execute(
                "UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 WHERE id=?",
                (cents, account["id"]),
            )
            reference = "TX-" + uuid.uuid4().hex[:12].upper()
            cur = con.execute(
                "INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                (reference, "DEPOSIT", account["id"], cents, "COMPLETED", body.description, key, fingerprint, user["id"]),
            )
            register_cash_movement(con, user, cur.lastrowid, account["branch_id"], "DEPOSIT", cents, account["currency"])
            self._post_deposit_or_withdrawal_ledger(con, cur.lastrowid, account["id"], cents, deposit=True)
            self.audit(con, user["id"], "DEPOSIT", "TRANSACTION", cur.lastrowid, reference)
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user["id"], "FINANCIAL_DEPOSIT", "INFO", f"reference={reference};amount_cents={cents}"))
            self.notify_client_users(
                con, account["client_id"], "TRANSACTION", "Dépôt effectué",
                f'Dépôt de {cents/100:.2f} {account["currency"]} sur le compte {account["account_number"]}.',
                "TRANSACTION", cur.lastrowid,
            )
            return OperationResult({
                "id": cur.lastrowid, "reference": reference, "message": "Dépôt effectué",
                "new_balance": (account["balance_cents"] + cents) / 100,
            })

    def withdraw(self, body, user: dict) -> OperationResult:
        cents = self._money_to_cents(body.amount)
        key = self._idempotency_key(body)
        fingerprint = self._fingerprint("WITHDRAWAL", body, cents)
        with transaction() as con:
            lock_idempotency_key(con, key)
            old = find_completed_by_key(con, key)
            if old:
                self._ensure_same_actor(old, user["id"], "created_by")
                self._ensure_matching_fingerprint(old, fingerprint)
                return OperationResult({"id": old["id"], "reference": old["reference"], "message": "Requête déjà traitée"})
            account = lock_account(con, body.source_account_id)
            if not account:
                raise TransactionServiceError(404, "Compte introuvable")
            self._assert_branch_access(user, account)
            if account["status"] != "ACTIVE":
                raise TransactionServiceError(400, "Compte non actif")
            if account["balance_cents"] < cents:
                raise TransactionServiceError(400, "Solde insuffisant")
            updated = con.execute(
                "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 "
                "WHERE id=? AND status='ACTIVE' AND balance_cents>=?",
                (cents, account["id"], cents),
            )
            # Keep a conditional write as the final invariant guard even after
            # locking and checking the row. This prevents a stale-read path from
            # ever committing a negative balance.
            if updated.rowcount != 1:
                raise TransactionServiceError(400, "Solde insuffisant ou compte non actif")
            reference = "TX-" + uuid.uuid4().hex[:12].upper()
            cur = con.execute(
                "INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                (reference, "WITHDRAWAL", account["id"], cents, "COMPLETED", body.description, key, fingerprint, user["id"]),
            )
            register_cash_movement(con, user, cur.lastrowid, account["branch_id"], "WITHDRAWAL", cents, account["currency"])
            self._post_deposit_or_withdrawal_ledger(con, cur.lastrowid, account["id"], cents, deposit=False)
            self.audit(con, user["id"], "WITHDRAWAL", "TRANSACTION", cur.lastrowid, reference)
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user["id"], "FINANCIAL_WITHDRAWAL", "INFO", f"reference={reference};amount_cents={cents}"))
            self.notify_client_users(
                con, account["client_id"], "TRANSACTION", "Retrait effectué",
                f'Retrait de {cents/100:.2f} {account["currency"]} depuis le compte {account["account_number"]}.',
                "TRANSACTION", cur.lastrowid,
            )
            return OperationResult({
                "id": cur.lastrowid, "reference": reference, "message": "Retrait effectué",
                "new_balance": (account["balance_cents"] - cents) / 100,
            })

    @staticmethod
    def _post_deposit_or_withdrawal_ledger(con, transaction_id: int, account_id: int, cents: int, *, deposit: bool) -> None:
        if deposit:
            entries = [(None, "CASH_ASSET", "DEBIT", cents), (account_id, "CUSTOMER_LIABILITY", "CREDIT", cents)]
        else:
            entries = [(account_id, "CUSTOMER_LIABILITY", "DEBIT", cents), (None, "CASH_ASSET", "CREDIT", cents)]
        post_ledger(con, transaction_id, entries)

    def transfer(self, body, user: dict) -> OperationResult:
        if not body.destination_account_id or body.destination_account_id == body.source_account_id:
            raise TransactionServiceError(400, "Deux comptes distincts sont nécessaires")
        cents = self._money_to_cents(body.amount)
        key = self._idempotency_key(body)
        fingerprint = self._fingerprint("TRANSFER", body, cents)
        with transaction() as con:
            lock_idempotency_key(con, key)
            old = find_completed_by_key(con, key)
            if old:
                self._ensure_same_actor(old, user["id"], "created_by")
                self._ensure_matching_fingerprint(old, fingerprint)
                return OperationResult({"id": old["id"], "reference": old["reference"], "message": "Requête déjà traitée"})
            pending = find_approval_by_key(con, key)
            if pending:
                self._ensure_same_actor(pending, user["id"], "requested_by")
                self._ensure_matching_fingerprint(pending, fingerprint)
                if pending["status"] == "PENDING":
                    return OperationResult({
                        "approval_id": pending["id"], "reference": pending["reference"],
                        "status": pending["status"], "message": "Virement déjà soumis à validation",
                    }, 202)
                return OperationResult({
                    "approval_id": pending["id"], "reference": pending["reference"],
                    "status": pending["status"], "transaction_id": pending["transaction_id"],
                    "message": "Cette demande a déjà été traitée",
                })
            if cents >= self.approval_threshold_cents:
                return self._submit_approval(con, body, user, cents, key, fingerprint)
            return self._post_transfer(con, body, user, cents, key, fingerprint)

    def _load_transfer_accounts(self, con, body, user: dict, cents: int):
        rows = {row["id"]: row for row in lock_accounts(con, [body.source_account_id, body.destination_account_id])}
        if len(rows) != 2:
            raise TransactionServiceError(404, "Compte source ou destination introuvable")
        src, dst = rows[body.source_account_id], rows[body.destination_account_id]
        self._assert_branch_access(user, src)
        self._assert_branch_access(user, dst)
        self._same_branch_and_currency(src, dst)
        if src["balance_cents"] < cents:
            raise TransactionServiceError(400, "Solde insuffisant")
        return src, dst

    def _submit_approval(self, con, body, user, cents, key, fingerprint) -> OperationResult:
        # Store the transfer intent only; balances remain untouched until approval.
        src, dst = self._load_transfer_accounts(con, body, user, cents)
        reference = "AP-" + uuid.uuid4().hex[:12].upper()
        cur = con.execute(
            "INSERT INTO approval_requests(reference,request_type,source_account_id,destination_account_id,amount_cents,description,idempotency_key,request_hash,requested_by,currency) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (reference, "TRANSFER", src["id"], dst["id"], cents, body.description, key, fingerprint, user["id"], src["currency"]),
        )
        self.audit(con, user["id"], "TRANSFER_SUBMITTED", "APPROVAL_REQUEST", cur.lastrowid, reference)
        con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user["id"], "TRANSFER_AWAITING_APPROVAL", "WARNING", f"reference={reference};amount_cents={cents}"))
        self.notify_staff_roles(
            con, ("ADMIN",), "APPROVAL", "Virement en attente de validation",
            f"La demande {reference} nécessite une validation.", None, "APPROVAL_REQUEST", cur.lastrowid,
        )
        self.notify_staff_roles(
            con, ("MANAGER",), "APPROVAL", "Virement en attente de validation",
            f"La demande {reference} nécessite une validation.", src["branch_id"], "APPROVAL_REQUEST", cur.lastrowid,
        )
        self.notify_user(
            con, user["id"], "APPROVAL", "Demande de virement envoyée",
            f"Votre demande {reference} est en attente de validation.", "APPROVAL_REQUEST", cur.lastrowid,
        )
        return OperationResult({
            "approval_id": cur.lastrowid, "reference": reference, "status": "PENDING",
            "message": "Virement soumis à validation du manager; aucun solde n'a été modifié",
        }, 202)

    def _post_transfer(self, con, body, user, cents, key, fingerprint) -> OperationResult:
        src, dst = self._load_transfer_accounts(con, body, user, cents)
        debited = con.execute(
            "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 "
            "WHERE id=? AND status='ACTIVE' AND balance_cents>=?",
            (cents, src["id"], cents),
        )
        if debited.rowcount != 1:
            raise TransactionServiceError(400, "Solde insuffisant ou compte source non actif")
        credited = con.execute(
            "UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 "
            "WHERE id=? AND status='ACTIVE'",
            (cents, dst["id"]),
        )
        if credited.rowcount != 1:
            raise TransactionServiceError(409, "Compte destinataire non actif")
        reference = "TX-" + uuid.uuid4().hex[:12].upper()
        cur = con.execute(
            "INSERT INTO transactions(reference,transaction_type,source_account_id,destination_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (reference, "TRANSFER", src["id"], dst["id"], cents, "COMPLETED", body.description, key, fingerprint, user["id"]),
        )
        post_ledger(con, cur.lastrowid, [
            (src["id"], "CUSTOMER_LIABILITY", "DEBIT", cents),
            (dst["id"], "CUSTOMER_LIABILITY", "CREDIT", cents),
        ])
        self.audit(con, user["id"], "TRANSFER", "TRANSACTION", cur.lastrowid, reference)
        con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)", (user["id"], "FINANCIAL_TRANSFER", "INFO", f"reference={reference};amount_cents={cents}"))
        self.notify_client_users(
            con, src["client_id"], "TRANSACTION", "Virement envoyé",
            f'Virement sortant de {cents/100:.2f} {src["currency"]} · référence {reference}.',
            "TRANSACTION", cur.lastrowid,
        )
        self.notify_client_users(
            con, dst["client_id"], "TRANSACTION", "Virement reçu",
            f'Virement entrant de {cents/100:.2f} {dst["currency"]} · référence {reference}.',
            "TRANSACTION", cur.lastrowid,
        )
        return OperationResult({
            "id": cur.lastrowid, "reference": reference, "message": "Virement effectué",
            "source_balance": (src["balance_cents"] - cents) / 100,
            "destination_balance": (dst["balance_cents"] + cents) / 100,
        })
