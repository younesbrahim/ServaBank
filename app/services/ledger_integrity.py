"""Read-only reconciliation checks for the double-entry ledger."""
from __future__ import annotations

from typing import Any, Iterable

from app.database import managed_connection


class LedgerIntegrityService:
    """Detect missing, unbalanced, amount-mismatched and mixed-currency journals."""

    @staticmethod
    def analyze(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
        issues: list[dict[str, Any]] = []
        checked = 0
        for raw in rows:
            row = dict(raw)
            checked += 1
            transaction_id = row.get("transaction_id")
            amount = row.get("transaction_amount_cents")
            debits = int(row.get("debit_total_cents") or 0)
            credits = int(row.get("credit_total_cents") or 0)
            entries = int(row.get("entry_count") or 0)
            currency_count = int(row.get("currency_count") or 0)
            currency_mismatch_count = int(row.get("currency_mismatch_count") or 0)
            reasons: list[str] = []
            if entries == 0:
                reasons.append("MISSING_LEDGER_ENTRIES")
            else:
                if debits != credits:
                    reasons.append("UNBALANCED_DEBITS_CREDITS")
                if amount is not None and (debits != int(amount) or credits != int(amount)):
                    reasons.append("LEDGER_AMOUNT_MISMATCH")
                if currency_count > 1:
                    reasons.append("MIXED_CURRENCIES")
                if currency_mismatch_count > 0:
                    reasons.append("TRANSACTION_CURRENCY_MISMATCH")
            if reasons:
                issues.append({"transaction_id": transaction_id, "reasons": reasons})
        return {
            "checked_transactions": checked,
            "issue_count": len(issues),
            "healthy": not issues,
            "issues": issues[:100],
            "issues_truncated": len(issues) > 100,
            "read_only": True,
        }

    def inspect(self) -> dict[str, Any]:
        # LEFT JOIN is intentional: transactions without journal entries must be visible.
        with managed_connection() as con:
            rows = con.execute(
                "SELECT t.id AS transaction_id, t.amount_cents AS transaction_amount_cents, "
                "COUNT(le.id) AS entry_count, "
                "COALESCE(SUM(CASE WHEN le.entry_side='DEBIT' THEN le.amount_cents ELSE 0 END),0) AS debit_total_cents, "
                "COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE 0 END),0) AS credit_total_cents, "
                "COUNT(DISTINCT le.currency) AS currency_count, "
                "SUM(CASE WHEN le.id IS NOT NULL AND le.currency <> t.currency THEN 1 ELSE 0 END) AS currency_mismatch_count "
                "FROM transactions t LEFT JOIN ledger_entries le ON le.transaction_id=t.id "
                "GROUP BY t.id, t.amount_cents ORDER BY t.id DESC"
            ).fetchall()
        return self.analyze(rows)
