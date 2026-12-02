"""Double-entry ledger application service.

The service receives an already-open database connection so callers can post
journal entries inside the same transaction as balance and transaction updates.
It deliberately has no FastAPI dependency.
"""
from __future__ import annotations

from typing import Iterable

LedgerEntry = tuple[int | None, str, str, int]


class LedgerValidationError(ValueError):
    """Raised when a journal cannot satisfy the transaction's ledger invariant."""


class LedgerService:
    @staticmethod
    def post(con, transaction_id: int, entries: Iterable[LedgerEntry]) -> None:
        """Insert a balanced journal; each debit/credit total must equal transaction amount."""
        if not isinstance(transaction_id, int) or isinstance(transaction_id, bool) or transaction_id <= 0:
            raise LedgerValidationError("Identifiant de transaction invalide")
        try:
            normalized = list(entries)
        except TypeError as exc:
            raise LedgerValidationError("Format d'écritures comptables invalide") from exc
        if len(normalized) < 2:
            raise LedgerValidationError("Un journal comptable doit contenir au moins deux écritures")

        allowed_codes = {
            "CUSTOMER_LIABILITY", "CASH_ASSET", "BANK_CLEARING",
            "INTEREST_EXPENSE", "FEE_REVENUE",
        }
        for entry in normalized:
            if not isinstance(entry, (tuple, list)) or len(entry) != 4:
                raise LedgerValidationError("Format d'écriture comptable invalide")
            account_id, ledger_code, side, amount = entry
            if not isinstance(ledger_code, str) or ledger_code not in allowed_codes:
                raise LedgerValidationError("Compte comptable inconnu")
            if side not in ("DEBIT", "CREDIT"):
                raise LedgerValidationError("Sens d'écriture comptable invalide")
            if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                raise LedgerValidationError("Le montant comptable doit être un nombre entier positif en centimes")
            if ledger_code == "CUSTOMER_LIABILITY":
                if not isinstance(account_id, int) or isinstance(account_id, bool) or account_id <= 0:
                    raise LedgerValidationError("Une écriture de passif client doit référencer un compte valide")
            elif account_id is not None:
                raise LedgerValidationError("Les comptes généraux ne doivent pas référencer un compte client")

        debit_total = sum(amount for _, _, side, amount in normalized if side == "DEBIT")
        credit_total = sum(amount for _, _, side, amount in normalized if side == "CREDIT")
        transaction = con.execute(
            "SELECT amount_cents,currency FROM transactions WHERE id=?", (transaction_id,)
        ).fetchone()
        if (
            not transaction
            or debit_total <= 0
            or debit_total != credit_total
            or debit_total != transaction["amount_cents"]
        ):
            raise LedgerValidationError(
                "Écritures comptables déséquilibrées ou différentes du montant de la transaction"
            )

        con.executemany(
            "INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents,currency) VALUES(?,?,?,?,?,?)",
            [
                (transaction_id, account_id, code, side, amount, transaction["currency"])
                for account_id, code, side, amount in normalized
            ],
        )


def post_ledger(con, transaction_id: int, entries: Iterable[LedgerEntry]) -> None:
    """Compatibility function used by existing API routes and tests."""
    LedgerService.post(con, transaction_id, entries)
