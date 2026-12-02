"""Daily cash drawer lifecycle with atomic expected-cash reconciliation."""
from __future__ import annotations
from datetime import date
import sqlite3
from decimal import Decimal, InvalidOperation
from app.database import managed_connection, transaction, DB_BACKEND
from app.services.audit_chain import append_audit


class CashServiceError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _cents(value) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise CashServiceError(400, "Montant invalide")
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        raise CashServiceError(400, "Le montant doit être positif ou nul et comporter au maximum deux décimales")
    return int(amount * 100)


def _money(cents):
    return int(cents or 0) / 100


def _currency(value):
    code = str(value or "DZD").upper()
    if len(code) != 3 or not code.isalpha() or not code.isascii() or not code.isupper():
        raise CashServiceError(400, "Code devise invalide")
    return code


def _assert_active_currency(con, code):
    if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (code,)).fetchone():
        raise CashServiceError(400, "Devise inactive ou inconnue")


class CashService:
    def current(self, user, currency="DZD"):
        currency = _currency(currency)
        with managed_connection() as con:
            _assert_active_currency(con, currency)
            session = con.execute(
                "SELECT cs.*,u.username, b.name AS branch_name FROM cash_sessions cs "
                "JOIN users u ON u.id=cs.teller_user_id JOIN branches b ON b.id=cs.branch_id "
                "WHERE cs.teller_user_id=? AND cs.status='OPEN' AND cs.currency=? ORDER BY cs.id DESC LIMIT 1",
                (user['id'], currency),
            ).fetchone()
            if not session:
                return {"session": None, "movements": []}
            movements = con.execute(
                "SELECT cm.*,t.reference FROM cash_movements cm JOIN transactions t ON t.id=cm.transaction_id "
                "WHERE cm.session_id=? ORDER BY cm.id DESC LIMIT 200", (session['id'],)
            ).fetchall()
        s = dict(session)
        for key in ("opening_amount_cents", "expected_amount_cents", "actual_amount_cents", "variance_amount_cents"):
            s[key.replace("_cents", "")] = _money(s[key]) if s[key] is not None else None
        return {"session": s, "movements": [dict(r, amount=_money(r['amount_cents'])) for r in movements]}

    def open(self, user, opening_amount, currency="DZD"):
        currency = _currency(currency)
        if user['role'] not in ('TELLER', 'MANAGER'):
            raise CashServiceError(403, "Seuls les employés habilités peuvent ouvrir une caisse")
        if not user.get('branch_id'):
            raise CashServiceError(400, "Aucune agence n'est associée à cet utilisateur")
        cents = _cents(opening_amount)
        try:
            with transaction() as con:
                _assert_active_currency(con, currency)
                existing = con.execute("SELECT id FROM cash_sessions WHERE teller_user_id=? AND status='OPEN' AND currency=?", (user['id'], currency)).fetchone()
                if existing:
                    raise CashServiceError(409, "Vous avez déjà une caisse ouverte")
                cur = con.execute(
                    "INSERT INTO cash_sessions(teller_user_id,branch_id,session_date,opening_amount_cents,expected_amount_cents,currency) VALUES(?,?,?,?,?,?)",
                    (user['id'], user['branch_id'], date.today().isoformat(), cents, cents, currency),
                )
                session_id = cur.lastrowid
                append_audit(con, user['id'], 'CASH_SESSION_OPENED', 'CASH_SESSION', session_id, f'opening_cents={cents};currency={currency}')
                con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)",
                            (user['id'], 'CASH_SESSION_OPENED', 'INFO', f'session_id={session_id};currency={currency}'))
        except sqlite3.IntegrityError as exc:
            raise CashServiceError(409, "Vous avez déjà une caisse ouverte") from exc
        return {"id": session_id, "status": "OPEN", "currency": currency}

    def list(self, user, session_date=None, limit=100):
        where, args = [], []
        if user['role'] != 'ADMIN':
            where.append('cs.branch_id=?'); args.append(user.get('branch_id'))
        if session_date:
            where.append('cs.session_date=?'); args.append(session_date)
        sql = "SELECT cs.*,u.username,b.name branch_name FROM cash_sessions cs JOIN users u ON u.id=cs.teller_user_id JOIN branches b ON b.id=cs.branch_id"
        if where: sql += ' WHERE ' + ' AND '.join(where)
        sql += ' ORDER BY cs.id DESC LIMIT ?'; args.append(max(1, min(int(limit), 300)))
        with managed_connection() as con:
            rows = con.execute(sql, args).fetchall()
        out=[]
        for row in rows:
            item=dict(row)
            for k in ('opening_amount_cents','expected_amount_cents','actual_amount_cents','variance_amount_cents'):
                item[k.replace('_cents','')] = _money(item[k]) if item[k] is not None else None
            out.append(item)
        return {"items": out}

    def close(self, user, session_id, actual_amount, note=''):
        actual = _cents(actual_amount)
        if len(note or '') > 500:
            raise CashServiceError(400, "Commentaire trop long")
        with transaction() as con:
            session = con.execute("SELECT * FROM cash_sessions WHERE id=?" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""), (session_id,)).fetchone()
            if not session:
                raise CashServiceError(404, "Session de caisse introuvable")
            if user['role'] == 'TELLER' and session['teller_user_id'] != user['id']:
                raise CashServiceError(403, "Vous ne pouvez clôturer que votre propre caisse")
            if user['role'] != 'ADMIN' and session['branch_id'] != user.get('branch_id'):
                raise CashServiceError(403, "Session située dans une autre agence")
            if session['status'] != 'OPEN':
                raise CashServiceError(409, "Cette caisse est déjà clôturée")
            expected = int(session['expected_amount_cents'])
            variance = actual - expected
            changed = con.execute(
                "UPDATE cash_sessions SET actual_amount_cents=?,variance_amount_cents=?,status='CLOSED',closed_at=CURRENT_TIMESTAMP,closing_note=? WHERE id=? AND status='OPEN'",
                (actual, variance, (note or '').strip(), session_id),
            )
            if changed.rowcount != 1:
                raise CashServiceError(409, "La caisse a été clôturée simultanément par un autre utilisateur")
            details=f'expected_cents={expected};actual_cents={actual};variance_cents={variance};currency={session["currency"]}'
            append_audit(con, user['id'], 'CASH_SESSION_CLOSED', 'CASH_SESSION', session_id, details)
            severity = 'WARNING' if variance else 'INFO'
            con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)",
                        (user['id'], 'CASH_SESSION_CLOSED', severity, details))
            if variance:
                recipients = con.execute("SELECT id FROM users WHERE active=1 AND (role='ADMIN' OR (role='MANAGER' AND branch_id=?))", (session['branch_id'],)).fetchall()
                for recipient in recipients:
                    con.execute("INSERT INTO notifications(user_id,category,title,message,entity_type,entity_id) VALUES(?,?,?,?,?,?)",
                                (recipient['id'], 'CASH', 'Écart de caisse détecté', f'Écart de {variance/100:.2f} {session['currency']} à la clôture de la session #{session_id}.', 'CASH_SESSION', session_id))
        return {"id": session_id, "status": "CLOSED", "expected_amount": _money(expected), "actual_amount": _money(actual), "variance": _money(variance), "currency": session["currency"]}


def register_cash_movement(con, user, transaction_id, branch_id, movement_type, amount_cents, currency="DZD"):
    """Attach cash operations to an active currency-matched drawer atomically."""
    currency = _currency(currency)
    if user.get('role') not in ('TELLER', 'MANAGER'):
        return None
    session = con.execute("SELECT * FROM cash_sessions WHERE teller_user_id=? AND status='OPEN' AND currency=? ORDER BY id DESC LIMIT 1" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""), (user['id'], currency)).fetchone()
    required = str(__import__('os').getenv('BANK_REQUIRE_CASH_SESSION', '0')).strip().lower() in ('1','true','yes','on')
    if not session:
        other_currency_session = con.execute("SELECT currency FROM cash_sessions WHERE teller_user_id=? AND status='OPEN' LIMIT 1", (user['id'],)).fetchone()
        if other_currency_session:
            from app.services.errors import TransactionServiceError
            raise TransactionServiceError(409, f"Votre caisse ouverte est en {other_currency_session['currency']}; ouvrez une caisse distincte en {currency} pour cette opération")
        if required:
            from app.services.errors import TransactionServiceError
            raise TransactionServiceError(409, "Ouvrez votre caisse quotidienne avant un dépôt ou un retrait")
        return None
    if session['branch_id'] != branch_id:
        from app.services.errors import TransactionServiceError
        raise TransactionServiceError(403, "La caisse active appartient à une autre agence")
    direction = 'IN' if movement_type == 'DEPOSIT' else 'OUT'
    delta = int(amount_cents) if direction == 'IN' else -int(amount_cents)
    if direction == 'OUT' and int(session['expected_amount_cents']) < int(amount_cents):
        from app.services.errors import TransactionServiceError
        raise TransactionServiceError(409, "Espèces insuffisantes dans votre tiroir de caisse")
    con.execute("INSERT INTO cash_movements(session_id,transaction_id,movement_type,direction,amount_cents,currency) VALUES(?,?,?,?,?,?)",
                (session['id'], transaction_id, movement_type, direction, amount_cents, currency))
    con.execute("UPDATE cash_sessions SET expected_amount_cents=expected_amount_cents+? WHERE id=? AND status='OPEN'", (delta, session['id']))
    return session['id']
