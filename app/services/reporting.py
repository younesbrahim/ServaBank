"""Read-only reporting queries, aggregated in the database for scalability."""
from __future__ import annotations

from typing import Any

from app.database import managed_connection


class ReportingService:
    """Branch-aware financial reports and complete ledger integrity checks."""

    def stats(self, user: dict) -> dict[str, Any]:
        scope = ""
        args: list[Any] = []
        if user["role"] != "ADMIN":
            scope = " AND (s.branch_id=? OR d.branch_id=?)"
            args.extend([user.get("branch_id"), user.get("branch_id")])

        aggregate_sql = (
            "SELECT t.currency,"
            "COALESCE(SUM(CASE WHEN t.transaction_type='DEPOSIT' THEN t.amount_cents ELSE 0 END),0) deposits_cents, "
            "COALESCE(SUM(CASE WHEN t.transaction_type='WITHDRAWAL' THEN t.amount_cents ELSE 0 END),0) withdrawals_cents, "
            "COALESCE(SUM(CASE WHEN t.transaction_type='TRANSFER' THEN t.amount_cents ELSE 0 END),0) transfers_cents "
            "FROM transactions t "
            "LEFT JOIN accounts s ON s.id=t.source_account_id "
            "LEFT JOIN accounts d ON d.id=t.destination_account_id "
            "WHERE t.status='COMPLETED'" + scope + " GROUP BY t.currency"
        )
        ledger_sql = "SELECT COUNT(*) FROM ledger_entries le"
        ledger_args: list[Any] = []
        if user["role"] != "ADMIN":
            ledger_sql += (
                " JOIN transactions t ON t.id=le.transaction_id "
                "LEFT JOIN accounts s ON s.id=t.source_account_id "
                "LEFT JOIN accounts d ON d.id=t.destination_account_id "
                "WHERE s.branch_id=? OR d.branch_id=?"
            )
            ledger_args = [user.get("branch_id"), user.get("branch_id")]

        with managed_connection() as con:
            rows = con.execute(aggregate_sql, args).fetchall()
            active_codes = [row['code'] for row in con.execute("SELECT code FROM currencies WHERE active=1 ORDER BY code").fetchall()]
            ledger_count = con.execute(ledger_sql, ledger_args).fetchone()[0]

        by_currency: dict[str, dict[str, float]] = {}
        for row in rows:
            deposits = int(row["deposits_cents"])
            withdrawals = int(row["withdrawals_cents"])
            transfers = int(row["transfers_cents"])
            by_currency[row["currency"]] = {
                "deposits": deposits / 100,
                "withdrawals": withdrawals / 100,
                "transfers": transfers / 100,
                "net_flow": (deposits - withdrawals) / 100,
            }
        for code in active_codes:
            by_currency.setdefault(code, {"deposits": 0.0, "withdrawals": 0.0, "transfers": 0.0, "net_flow": 0.0})
        default = by_currency["DZD"]
        return {
            "deposits": default["deposits"],
            "withdrawals": default["withdrawals"],
            "transfers": default["transfers"],
            "net_flow": default["net_flow"],
            "by_currency": by_currency,
            "ledger_entries": ledger_count,
        }

    def verify_ledger(self, user: dict, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Check every visible transaction; paginate only the mismatch details.

        The earlier implementation silently inspected only the newest 1,000 rows and
        could therefore report a healthy ledger while an older transaction was broken.
        This implementation computes the global scoped mismatch count in SQL and
        separately returns a bounded page of the mismatching transactions.
        """
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("Invalid ledger verification pagination")

        where = ""
        args: list[Any] = []
        if user["role"] != "ADMIN":
            where = " WHERE s.branch_id=? OR d.branch_id=?"
            args.extend([user.get("branch_id"), user.get("branch_id")])

        per_transaction = (
            "SELECT t.id,t.reference,"
            "COALESCE(SUM(CASE WHEN le.entry_side='DEBIT' THEN le.amount_cents ELSE 0 END),0) debit,"
            "COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE 0 END),0) credit "
            "FROM transactions t "
            "LEFT JOIN ledger_entries le ON le.transaction_id=t.id "
            "LEFT JOIN accounts s ON s.id=t.source_account_id "
            "LEFT JOIN accounts d ON d.id=t.destination_account_id" + where +
            " GROUP BY t.id,t.reference"
        )
        with managed_connection() as con:
            counts = con.execute(
                "WITH per_transaction AS (" + per_transaction + ") "
                "SELECT COUNT(*) AS total_transactions, "
                "COALESCE(SUM(CASE WHEN debit != credit OR debit = 0 THEN 1 ELSE 0 END),0) AS mismatch_count "
                "FROM per_transaction",
                args,
            ).fetchone()
            mismatches = con.execute(
                "WITH per_transaction AS (" + per_transaction + ") "
                "SELECT id,reference,debit,credit FROM per_transaction "
                "WHERE debit != credit OR debit = 0 ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [limit, offset],
            ).fetchall()

        total_transactions = int(counts["total_transactions"])
        mismatch_count = int(counts["mismatch_count"])
        items = [dict(row) for row in mismatches]
        return {
            "balanced": mismatch_count == 0,
            "checked_transactions": total_transactions,
            "total_transactions": total_transactions,
            "mismatch_count": mismatch_count,
            "mismatches": items,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < mismatch_count,
        }

    def financial_report(self, user: dict, *, period: str, on: str, currency: str = "DZD") -> dict[str, Any]:
        """Return a scoped daily/monthly report for exactly one currency.

        Amounts from different currencies are never added together. DZD remains
        the default for backwards compatibility; EUR can be selected explicitly.
        """
        from datetime import date
        from calendar import monthrange

        if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isalpha() or not currency.isupper():
            raise ValueError("currency must be a three-letter uppercase code")
        if period == "daily":
            try:
                selected = date.fromisoformat(on)
            except ValueError as exc:
                raise ValueError("on must be an ISO date (YYYY-MM-DD)") from exc
            start = selected.isoformat()
            end = start
        elif period == "monthly":
            try:
                selected = date.fromisoformat(on + "-01")
            except ValueError as exc:
                raise ValueError("on must be an ISO month (YYYY-MM)") from exc
            start = selected.replace(day=1).isoformat()
            end = selected.replace(day=monthrange(selected.year, selected.month)[1]).isoformat()
        else:
            raise ValueError("period must be daily or monthly")

        backend = __import__('app.database', fromlist=['DB_BACKEND']).DB_BACKEND
        date_col = "CAST(t.created_at AS DATE)" if backend == 'postgresql' else "date(t.created_at)"
        date_predicate = f"{date_col}>=CAST(? AS DATE) AND {date_col}<=CAST(? AS DATE)" if backend == 'postgresql' else f"{date_col}>=? AND {date_col}<=?"
        scope = ""
        scope_args: list[Any] = []
        if user["role"] != "ADMIN":
            scope = " AND (s.branch_id=? OR d.branch_id=?)"
            scope_args = [user.get("branch_id"), user.get("branch_id")]
        base = (
            " FROM transactions t LEFT JOIN accounts s ON s.id=t.source_account_id "
            "LEFT JOIN accounts d ON d.id=t.destination_account_id "
            "LEFT JOIN users u ON u.id=t.created_by "
            f"WHERE t.status='COMPLETED' AND {date_predicate} AND t.currency=?" + scope
        )
        args = [start, end, currency] + scope_args
        with managed_connection() as con:
            if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (currency,)).fetchone():
                raise ValueError("currency is inactive or unknown")
            rows = con.execute(
                "SELECT t.transaction_type,COUNT(*) count,COALESCE(SUM(t.amount_cents),0) amount_cents" + base +
                " GROUP BY t.transaction_type ORDER BY t.transaction_type", args
            ).fetchall()

            branch_filter = " WHERE b.id=?" if user["role"] != "ADMIN" else ""
            branch_args: list[Any] = [start, end, currency]
            if user["role"] != "ADMIN":
                branch_args.append(user.get("branch_id"))
            by_branch = con.execute(
                "SELECT b.id,b.code,b.name,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='DEPOSIT' THEN t.amount_cents ELSE 0 END),0) deposits_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='WITHDRAWAL' THEN t.amount_cents ELSE 0 END),0) withdrawals_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='FEE' THEN t.amount_cents ELSE 0 END),0) fees_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='INTEREST' THEN t.amount_cents ELSE 0 END),0) interest_cents,"
                "COUNT(DISTINCT t.id) operations FROM branches b LEFT JOIN transactions t ON t.status='COMPLETED' "
                "AND " + date_predicate + " AND t.currency=? "
                "AND (t.source_account_id IN (SELECT id FROM accounts WHERE branch_id=b.id) "
                "OR t.destination_account_id IN (SELECT id FROM accounts WHERE branch_id=b.id))" +
                branch_filter + " GROUP BY b.id,b.code,b.name ORDER BY b.name", branch_args
            ).fetchall()

            employee_args: list[Any] = [start, end, currency]
            employee_scope = " AND u.branch_id=?" if user["role"] != 'ADMIN' else ""
            if user["role"] != 'ADMIN':
                employee_args.append(user.get('branch_id'))
            by_employee = con.execute(
                "SELECT u.id,u.username,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='DEPOSIT' THEN t.amount_cents ELSE 0 END),0) deposits_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='WITHDRAWAL' THEN t.amount_cents ELSE 0 END),0) withdrawals_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='FEE' THEN t.amount_cents ELSE 0 END),0) fees_cents,"
                "COALESCE(SUM(CASE WHEN t.transaction_type='INTEREST' THEN t.amount_cents ELSE 0 END),0) interest_cents,"
                "COUNT(t.id) operations FROM users u LEFT JOIN transactions t ON t.created_by=u.id AND t.status='COMPLETED' "
                "AND " + date_predicate + " AND t.currency=? "
                "LEFT JOIN accounts s ON s.id=t.source_account_id LEFT JOIN accounts d ON d.id=t.destination_account_id "
                "WHERE u.role IN ('ADMIN','MANAGER','TELLER')" + employee_scope +
                " GROUP BY u.id,u.username ORDER BY u.username", employee_args
            ).fetchall()

        summary = {r['transaction_type']: {"count": int(r['count']), "amount": int(r['amount_cents']) / 100} for r in rows}
        totals = {r['transaction_type']: int(r['amount_cents']) for r in rows}
        for key in ('DEPOSIT', 'WITHDRAWAL', 'TRANSFER', 'FEE', 'INTEREST'):
            totals.setdefault(key, 0)

        def amount_item(row):
            item = dict(row)
            for key in ('deposits_cents', 'withdrawals_cents', 'fees_cents', 'interest_cents'):
                item[key.replace('_cents', '')] = int(item[key]) / 100
            return item

        return {
            "period": period,
            "currency": currency,
            "date_from": start,
            "date_to": end,
            "summary": summary,
            "cash_flow": {
                "deposits": totals['DEPOSIT'] / 100,
                "withdrawals": totals['WITHDRAWAL'] / 100,
                "transfers": totals['TRANSFER'] / 100,
            },
            "profit_components": {
                "fees": totals['FEE'] / 100,
                "interest_expense": totals['INTEREST'] / 100,
                "fee_less_interest": (totals['FEE'] - totals['INTEREST']) / 100,
            },
            "by_branch": [amount_item(row) for row in by_branch],
            "by_employee": [amount_item(row) for row in by_employee],
            "profit_note": f"Contribution nette simplifiée en {currency} = frais collectés moins intérêts crédités. Ce rapport opérationnel n'est pas un compte de résultat réglementaire complet.",
        }

