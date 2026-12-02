"""Admin-managed currency catalog API.

The ledger currently stores amounts as integer hundredths. This route therefore
accepts only three-letter currency codes with a fixed two-decimal accounting
scale. It never creates exchange rates or enables cross-currency conversion.
"""
from __future__ import annotations

import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from app.database import managed_connection, transaction
from app.schemas.requests import StrictRequestModel
from app.services.audit_chain import append_audit


class CurrencyCreateIn(StrictRequestModel):
    code: str = Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    name: str = Field(min_length=2, max_length=80)
    symbol: str = Field(min_length=1, max_length=8)
    # The current accounting engine stores cents (scale=2). Do not allow a
    # misleading scale that the underlying ledger cannot represent safely.
    minor_units: int = Field(default=2, ge=2, le=2)


class CurrencyStatusIn(StrictRequestModel):
    active: bool


def _code(value: str) -> str:
    normalized = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", normalized):
        raise HTTPException(422, "Le code devise doit contenir exactement trois lettres majuscules")
    return normalized


def build_currency_router(current_user, require_roles):
    router = APIRouter(tags=["Currency catalog"])

    @router.get("/api/currencies")
    def active_currencies(user=Depends(current_user)):
        with managed_connection() as con:
            rows = con.execute(
                "SELECT code,name,symbol,minor_units,active FROM currencies WHERE active=1 ORDER BY code"
            ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/api/admin/currencies")
    def currency_catalog(user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                "SELECT c.code,c.name,c.symbol,c.minor_units,c.active,c.created_at,c.created_by,"
                "(SELECT COUNT(*) FROM accounts a WHERE a.currency=c.code) account_count,"
                "(SELECT COUNT(*) FROM transactions t WHERE t.currency=c.code) transaction_count,"
                "(SELECT COUNT(*) FROM ledger_entries le WHERE le.currency=c.code) ledger_entry_count,"
                "(SELECT COUNT(*) FROM approval_requests ar WHERE ar.currency=c.code) approval_count,"
                "(SELECT COUNT(*) FROM cash_sessions cs WHERE cs.currency=c.code) cash_session_count,"
                "(SELECT COUNT(*) FROM cash_movements cm WHERE cm.currency=c.code) cash_movement_count,"
                "(SELECT COUNT(*) FROM transfer_limits tl WHERE tl.currency=c.code) transfer_limit_count,"
                "(SELECT COUNT(*) FROM beneficiaries b WHERE b.currency=c.code) beneficiary_count,"
                "(SELECT COUNT(*) FROM scheduled_transfers st WHERE st.currency=c.code) scheduled_transfer_count "
                "FROM currencies c ORDER BY c.active DESC,c.code"
            ).fetchall()
        result = []
        usage_fields = (
            "account_count", "transaction_count", "ledger_entry_count", "approval_count",
            "cash_session_count", "cash_movement_count", "transfer_limit_count",
            "beneficiary_count", "scheduled_transfer_count",
        )
        for row in rows:
            item = dict(row)
            item["usage_count"] = sum(int(item.get(field) or 0) for field in usage_fields)
            result.append(item)
        return result

    @router.post("/api/admin/currencies", status_code=201)
    def create_currency(body: CurrencyCreateIn, user=Depends(require_roles("ADMIN"))):
        code = _code(body.code)
        name = body.name.strip()
        symbol = body.symbol.strip()
        if not name or not symbol:
            raise HTTPException(422, "Le nom et le symbole de la devise sont obligatoires")
        try:
            with transaction() as con:
                existing = con.execute(
                    "SELECT code FROM currencies WHERE code=? OR lower(name)=lower(?)",
                    (code, name),
                ).fetchone()
                if existing:
                    raise HTTPException(409, "Ce code ou ce nom de devise existe déjà")
                cur = con.execute(
                    "INSERT INTO currencies(code,name,symbol,minor_units,active,created_by) VALUES(?,?,?,?,1,?)",
                    (code, name, symbol, 2, user["id"]),
                )
                currency_id = code
                append_audit(
                    con, user["id"], "CURRENCY_CREATED", "CURRENCY", None,
                    f"code={code};name={name};minor_units=2",
                )
        except Exception as exc:
            # SQLite raises IntegrityError; psycopg exposes SQLSTATE 23505 for
            # the same unique-index race on PostgreSQL. Keep both backends
            # aligned and avoid turning a duplicate into an opaque HTTP 500.
            if isinstance(exc, sqlite3.IntegrityError) or getattr(exc, "sqlstate", None) == "23505":
                raise HTTPException(409, "Ce code ou ce nom de devise existe déjà") from exc
            raise
        return {"code": currency_id, "name": name, "symbol": symbol, "minor_units": 2, "active": 1}

    @router.patch("/api/admin/currencies/{currency_code}/status")
    def set_currency_status(currency_code: str, body: CurrencyStatusIn, user=Depends(require_roles("ADMIN"))):
        code = _code(currency_code)
        with transaction() as con:
            row = con.execute("SELECT code,active FROM currencies WHERE code=?", (code,)).fetchone()
            if not row:
                raise HTTPException(404, "Devise introuvable")
            if not body.active and code in {"DZD", "EUR"}:
                raise HTTPException(409, "Les devises de base DZD et EUR ne peuvent pas être désactivées")
            if not body.active:
                usage = {}
                for table in ("accounts", "transactions", "ledger_entries", "approval_requests", "cash_sessions", "cash_movements", "transfer_limits", "beneficiaries", "scheduled_transfers"):
                    usage[table] = int(con.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE currency=?", (code,)
                    ).fetchone()[0])
                if any(usage.values()):
                    raise HTTPException(
                        409,
                        "Cette devise est déjà utilisée. Les comptes, opérations et historiques doivent être conservés; elle ne peut pas être désactivée.",
                    )
            con.execute("UPDATE currencies SET active=? WHERE code=?", (1 if body.active else 0, code))
            append_audit(
                con, user["id"], "CURRENCY_STATUS_CHANGED", "CURRENCY", None,
                f"code={code};active={int(body.active)}",
            )
        return {"code": code, "active": body.active}

    return router
