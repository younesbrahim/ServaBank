"""Read-only reconciliation of customer account balances against ledger liabilities."""
from __future__ import annotations

from typing import Any, Iterable

from app.database import managed_connection


class AccountReconciliationService:
    """Compare each account's stored balance with its net customer-liability ledger."""

    @staticmethod
    def analyze(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
        issues: list[dict[str, Any]] = []
        checked = 0
        for raw in rows:
            row = dict(raw)
            checked += 1
            account_id = row.get("account_id")
            balance = int(row.get("balance_cents") or 0)
            debits = int(row.get("debit_total_cents") or 0)
            credits = int(row.get("credit_total_cents") or 0)
            ledger_net = credits - debits
            reasons: list[str] = []
            if debits < 0 or credits < 0:
                reasons.append("NEGATIVE_LEDGER_TOTAL")
            if ledger_net < 0:
                reasons.append("NEGATIVE_CUSTOMER_LIABILITY")
            if balance != ledger_net:
                reasons.append("ACCOUNT_BALANCE_MISMATCH")
            if reasons:
                issues.append({
                    "account_id": account_id,
                    "currency": row.get("currency"),
                    "balance_cents": balance,
                    "ledger_net_cents": ledger_net,
                    "debit_total_cents": debits,
                    "credit_total_cents": credits,
                    "difference_cents": balance - ledger_net,
                    "reasons": reasons,
                })
        return {
            "checked_accounts": checked,
            "issue_count": len(issues),
            "healthy": not issues,
            "issues": issues[:100],
            "issues_truncated": len(issues) > 100,
            "basis": "balance_cents == customer_liability_credits - customer_liability_debits",
            "read_only": True,
        }

    def inspect(self) -> dict[str, Any]:
        # Account-level grouping keeps currencies separate and preserves zero-entry accounts.
        with managed_connection() as con:
            rows = con.execute(
                "SELECT a.id AS account_id, a.balance_cents, a.currency, "
                "COALESCE(SUM(CASE WHEN le.entry_side='DEBIT' THEN le.amount_cents ELSE 0 END),0) AS debit_total_cents, "
                "COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE 0 END),0) AS credit_total_cents "
                "FROM accounts a LEFT JOIN ledger_entries le "
                "ON le.account_id=a.id AND le.ledger_account_code='CUSTOMER_LIABILITY' "
                "GROUP BY a.id, a.balance_cents, a.currency ORDER BY a.id"
            ).fetchall()
        return self.analyze(rows)
