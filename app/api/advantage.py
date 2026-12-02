"""SEREVA Advantage offers and installment-financing lifecycle."""
from __future__ import annotations

import calendar
import json
import hashlib
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, model_validator

from app.database import managed_connection, transaction, DB_BACKEND
from app.repositories.accounts import lock_account
from app.repositories.transactions import lock_idempotency_key
from app.services.ledger import post_ledger
from app.schemas.requests import StrictRequestModel


class MerchantIn(StrictRequestModel):
    merchant_code: str = Field(min_length=3, max_length=32, pattern=r"^[A-Z0-9_-]+$")
    legal_name: str = Field(min_length=2, max_length=160)
    registration_reference: str = Field(min_length=3, max_length=120)
    settlement_account_id: int = Field(gt=0)


class MerchantVerificationIn(StrictRequestModel):
    settlement_account_evidence_reference: str = Field(min_length=3, max_length=120)


class OfferIn(StrictRequestModel):
    offer_code: str = Field(min_length=3, max_length=32, pattern=r"^[A-Z0-9_-]+$")
    title: str = Field(min_length=3, max_length=140)
    description: str = Field(default="", max_length=2000)
    merchant_id: int = Field(gt=0)
    product_name: str = Field(min_length=2, max_length=160)
    cash_price_cents: int = Field(gt=0, le=100_000_000_000)
    promotional_price_cents: int = Field(gt=0, le=100_000_000_000)
    down_payment_cents: int = Field(default=0, ge=0, le=100_000_000_000)
    total_repayment_cents: int = Field(gt=0, le=100_000_000_000)
    installment_count: int = Field(ge=1, le=120)
    first_due_days: int = Field(default=30, ge=1, le=90)
    minimum_tenure_months: int = Field(default=0, ge=0, le=600)
    minimum_income_cents: int = Field(default=0, ge=0)
    maximum_debt_ratio_bps: int = Field(default=3500, ge=100, le=8000)
    expires_at: str | None = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def valid_financing(self):
        if self.promotional_price_cents > self.cash_price_cents:
            raise ValueError("Promotional price cannot exceed cash price")
        principal = self.promotional_price_cents - self.down_payment_cents
        if principal <= 0 or self.total_repayment_cents < principal:
            raise ValueError("Repayment total must cover a positive financed principal")
        if self.expires_at:
            try:
                datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("Invalid offer expiry timestamp") from exc
        return self


class IncomeVerificationIn(StrictRequestModel):
    monthly_net_income_cents: int = Field(ge=0, le=100_000_000_000)
    monthly_obligations_cents: int = Field(default=0, ge=0, le=100_000_000_000)
    evidence_reference: str = Field(min_length=3, max_length=120)
    review_note: str = Field(default="", max_length=500)


class ReviewIn(StrictRequestModel):
    decision: str = Field(pattern=r"^(APPROVED|REJECTED|IN_REVIEW)$")
    review_note: str = Field(default="", max_length=1000)


class AcceptIn(StrictRequestModel):
    totp_code: str = Field(pattern=r"^[0-9]{6}$")


class DownPaymentConfirmationIn(StrictRequestModel):
    external_reference: str = Field(min_length=4, max_length=120)
    idempotency_key: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(pattern=r"^[0-9]{6}$")


class DisbursementIn(StrictRequestModel):
    external_reference: str = Field(min_length=4, max_length=120)
    idempotency_key: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(pattern=r"^[0-9]{6}$")


class RepaymentIn(StrictRequestModel):
    source_account_id: int = Field(gt=0)
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(pattern=r"^[0-9]{6}$")
    settle_early: bool = False


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _offer_expired(value: str | None) -> bool:
    if not value:
        return False
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc) <= datetime.now(timezone.utc)
    except ValueError:
        return True


def _months_since(value: str | None) -> int:
    started = _parse_date(value)
    if not started:
        return 0
    today = datetime.now(timezone.utc).date()
    return max(0, (today.year - started.year) * 12 + today.month - started.month - (today.day < started.day))


def _event(con, entity_type: str, entity_id: int, actor_id: int | None, event_type: str, details: str = ""):
    con.execute("INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES(?,?,?,?,?)",
                (entity_type, entity_id, actor_id, event_type, details[:1000]))


def _branch_guard(user, client):
    if user["role"] == "MANAGER" and client["branch_id"] != user.get("branch_id"):
        raise HTTPException(404, "Client not found")


def _eligibility(con, client_id: int, offer):
    client = con.execute("SELECT id,branch_id,created_at,status FROM clients WHERE id=?", (client_id,)).fetchone()
    if not client or client["status"] != "ACTIVE":
        return {"eligible": False, "reasons": ["CUSTOMER_NOT_ACTIVE"]}
    profile = con.execute("SELECT monthly_net_income_cents,monthly_obligations_cents,verified_at FROM customer_financial_profiles WHERE client_id=?", (client_id,)).fetchone()
    active_account = con.execute("SELECT 1 FROM accounts WHERE client_id=? AND status='ACTIVE' AND currency='DZD' LIMIT 1", (client_id,)).fetchone()
    reasons = []
    if not active_account:
        reasons.append("ACTIVE_DZD_ACCOUNT_REQUIRED")
    tenure = _months_since(client["created_at"])
    if tenure < offer["minimum_tenure_months"]:
        reasons.append("INSUFFICIENT_RELATIONSHIP_TENURE")
    if not profile:
        reasons.append("VERIFIED_INCOME_REQUIRED")
        income = obligations = 0
    else:
        income = int(profile["monthly_net_income_cents"])
        obligations = int(profile["monthly_obligations_cents"])
        if income < offer["minimum_income_cents"]:
            reasons.append("INCOME_BELOW_MINIMUM")
        monthly_payment = (int(offer["total_repayment_cents"]) + int(offer["installment_count"]) - 1) // int(offer["installment_count"])
        if (obligations + monthly_payment) * 10000 > income * int(offer["maximum_debt_ratio_bps"]):
            reasons.append("AFFORDABILITY_LIMIT_EXCEEDED")
    return {"eligible": not reasons, "reasons": reasons, "relationship_months": tenure,
            "monthly_net_income_cents": income if profile else None,
            "monthly_obligations_cents": obligations if profile else None,
            "income_verified_at": profile["verified_at"] if profile else None}


def _month_add(d: date, months: int) -> date:
    month0 = d.month - 1 + months
    year = d.year + month0 // 12
    month = month0 % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def build_advantage_router(current_user, require_roles, audit, notify_user, notify_client_users, consume_step_up_totp):
    router = APIRouter(tags=["SEREVA Advantage"])

    @router.post("/api/admin/advantage/merchants", status_code=201)
    def create_merchant(body: MerchantIn, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            account = con.execute("SELECT id,client_id,status,currency FROM accounts WHERE id=?", (body.settlement_account_id,)).fetchone()
            if not account or account["status"] != "ACTIVE" or account["currency"] != "DZD":
                raise HTTPException(400, "Merchant settlement account must be an active DZD account")
            client_owner = account["client_id"]
            if client_owner is None:
                raise HTTPException(400, "Settlement account has no valid owner")
            cur = con.execute("INSERT INTO advantage_merchants(merchant_code,legal_name,registration_reference,settlement_account_id,created_by) VALUES(?,?,?,?,?)",
                              (body.merchant_code, body.legal_name.strip(), body.registration_reference.strip(), body.settlement_account_id, user["id"]))
            mid = cur.lastrowid
            _event(con, "MERCHANT", mid, user["id"], "CREATED", body.merchant_code)
            audit(con, user["id"], "ADVANTAGE_MERCHANT_CREATED", "ADVANTAGE_MERCHANT", mid, body.merchant_code)
        return {"id": mid, "status": "PENDING"}

    @router.post("/api/admin/advantage/merchants/{merchant_id}/verify")
    def verify_merchant(merchant_id: int, body: MerchantVerificationIn, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            merchant = con.execute("SELECT m.id,a.status AS account_status,a.currency FROM advantage_merchants m JOIN accounts a ON a.id=m.settlement_account_id WHERE m.id=? AND m.status='PENDING'", (merchant_id,)).fetchone()
            if not merchant or merchant["account_status"] != "ACTIVE" or merchant["currency"] != "DZD":
                raise HTTPException(409, "Merchant or DZD settlement account is not eligible for verification")
            cur = con.execute("UPDATE advantage_merchants SET status='ACTIVE',verified_by=?,verified_at=CURRENT_TIMESTAMP,settlement_account_evidence_reference=? WHERE id=? AND status='PENDING'", (user["id"],body.settlement_account_evidence_reference.strip(), merchant_id))
            if cur.rowcount != 1:
                raise HTTPException(409, "Merchant was verified or changed by another operation")
            _event(con, "MERCHANT", merchant_id, user["id"], "VERIFIED", body.settlement_account_evidence_reference)
            audit(con, user["id"], "ADVANTAGE_MERCHANT_VERIFIED", "ADVANTAGE_MERCHANT", merchant_id, "Settlement evidence reference recorded")
        return {"id": merchant_id, "status": "ACTIVE"}

    @router.post("/api/admin/advantage/merchants/{merchant_id}/suspend")
    def suspend_merchant(merchant_id: int, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            changed = con.execute("UPDATE advantage_merchants SET status='SUSPENDED' WHERE id=? AND status='ACTIVE'", (merchant_id,))
            if changed.rowcount != 1:
                raise HTTPException(409, "Active merchant not found or already changed")
            _event(con, "MERCHANT", merchant_id, user["id"], "SUSPENDED")
            audit(con, user["id"], "ADVANTAGE_MERCHANT_SUSPENDED", "ADVANTAGE_MERCHANT", merchant_id)
        return {"id": merchant_id, "status": "SUSPENDED"}

    @router.get("/api/admin/advantage/merchants")
    def list_merchants(q: str = Query("", max_length=120), status: str = Query("ALL", pattern=r"^(ALL|PENDING|ACTIVE|SUSPENDED)$"), limit: int = Query(100, ge=1, le=300), user=Depends(require_roles("ADMIN"))):
        term = "%" + q.strip().lower() + "%"
        with managed_connection() as con:
            sql = "SELECT id,merchant_code,legal_name,registration_reference,settlement_account_id,status,created_at,verified_at FROM advantage_merchants WHERE lower(merchant_code || ' ' || legal_name || ' ' || registration_reference) LIKE ?"
            args = [term]
            if status != "ALL":
                sql += " AND status=?"
                args.append(status)
            rows = con.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit]).fetchall()
            return {"items": [dict(x) for x in rows]}

    @router.post("/api/admin/advantage/offers", status_code=201)
    def create_offer(body: OfferIn, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            merchant = con.execute("SELECT id,status FROM advantage_merchants WHERE id=?", (body.merchant_id,)).fetchone()
            if not merchant or merchant["status"] != "ACTIVE":
                raise HTTPException(400, "Only verified active merchants can be used")
            cur = con.execute("""INSERT INTO advantage_offers(offer_code,title,description,merchant_id,product_name,cash_price_cents,promotional_price_cents,down_payment_cents,total_repayment_cents,installment_count,first_due_days,minimum_tenure_months,minimum_income_cents,maximum_debt_ratio_bps,expires_at,created_by)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (body.offer_code,body.title.strip(),body.description.strip(),body.merchant_id,body.product_name.strip(),body.cash_price_cents,body.promotional_price_cents,body.down_payment_cents,body.total_repayment_cents,body.installment_count,body.first_due_days,body.minimum_tenure_months,body.minimum_income_cents,body.maximum_debt_ratio_bps,body.expires_at,user["id"]))
            oid = cur.lastrowid
            _event(con, "OFFER", oid, user["id"], "DRAFT_CREATED", body.offer_code)
            audit(con, user["id"], "ADVANTAGE_OFFER_CREATED", "ADVANTAGE_OFFER", oid, body.offer_code)
        return {"id": oid, "status": "DRAFT"}

    @router.get("/api/admin/advantage/offers")
    def list_admin_offers(user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            return {"items": [dict(x) for x in con.execute("SELECT o.*,m.legal_name AS merchant_name FROM advantage_offers o JOIN advantage_merchants m ON m.id=o.merchant_id ORDER BY o.id DESC").fetchall()]}

    @router.post("/api/admin/advantage/offers/{offer_id}/publish")
    def publish_offer(offer_id: int, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            cur = con.execute("""UPDATE advantage_offers SET status='PUBLISHED',published_at=CURRENT_TIMESTAMP
                WHERE id=? AND status='DRAFT' AND EXISTS(SELECT 1 FROM advantage_merchants m JOIN accounts a ON a.id=m.settlement_account_id WHERE m.id=advantage_offers.merchant_id AND m.status='ACTIVE' AND a.status='ACTIVE' AND a.currency='DZD')""", (offer_id,))
            if cur.rowcount != 1:
                raise HTTPException(409, "Offer is not a draft or its merchant is not active")
            _event(con, "OFFER", offer_id, user["id"], "PUBLISHED")
            audit(con, user["id"], "ADVANTAGE_OFFER_PUBLISHED", "ADVANTAGE_OFFER", offer_id)
        return {"id": offer_id, "status": "PUBLISHED"}

    @router.post("/api/admin/advantage/offers/{offer_id}/pause")
    def pause_offer(offer_id: int, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            cur = con.execute("UPDATE advantage_offers SET status='PAUSED' WHERE id=? AND status='PUBLISHED'", (offer_id,))
            if cur.rowcount != 1:
                raise HTTPException(404, "Published offer not found")
            _event(con, "OFFER", offer_id, user["id"], "PAUSED")
            audit(con, user["id"], "ADVANTAGE_OFFER_PAUSED", "ADVANTAGE_OFFER", offer_id)
        return {"id": offer_id, "status": "PAUSED"}

    @router.post("/api/admin/advantage/offers/{offer_id}/close")
    def close_offer(offer_id: int, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            changed = con.execute("UPDATE advantage_offers SET status='CLOSED' WHERE id=? AND status IN ('DRAFT','PUBLISHED','PAUSED')", (offer_id,))
            if changed.rowcount != 1:
                raise HTTPException(409, "Offer is already closed or unavailable")
            _event(con, "OFFER", offer_id, user["id"], "CLOSED")
            audit(con, user["id"], "ADVANTAGE_OFFER_CLOSED", "ADVANTAGE_OFFER", offer_id)
        return {"id": offer_id, "status": "CLOSED"}

    @router.put("/api/admin/advantage/clients/{client_id}/financial-profile")
    def verify_income(client_id: int, body: IncomeVerificationIn, user=Depends(require_roles("ADMIN", "MANAGER"))):
        with transaction() as con:
            client = con.execute("SELECT id,branch_id FROM clients WHERE id=?", (client_id,)).fetchone()
            if not client:
                raise HTTPException(404, "Client not found")
            _branch_guard(user, client)
            con.execute("""INSERT INTO customer_financial_profiles(client_id,monthly_net_income_cents,monthly_obligations_cents,evidence_reference,verified_by,verified_at,review_note)
                VALUES(?,?,?,?,?,CURRENT_TIMESTAMP,?) ON CONFLICT(client_id) DO UPDATE SET monthly_net_income_cents=excluded.monthly_net_income_cents,monthly_obligations_cents=excluded.monthly_obligations_cents,evidence_reference=excluded.evidence_reference,verified_by=excluded.verified_by,verified_at=CURRENT_TIMESTAMP,review_note=excluded.review_note""",
                (client_id,body.monthly_net_income_cents,body.monthly_obligations_cents,body.evidence_reference.strip(),user["id"],body.review_note.strip()))
            _event(con, "CLIENT", client_id, user["id"], "INCOME_VERIFIED", body.evidence_reference)
            audit(con, user["id"], "ADVANTAGE_INCOME_VERIFIED", "CLIENT", client_id, "Verified financial profile updated")
        return {"client_id": client_id, "verified": True}

    @router.get("/api/advantage/offers")
    def list_customer_offers(user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with managed_connection() as con:
            rows = con.execute("""SELECT o.*,m.legal_name AS merchant_name FROM advantage_offers o JOIN advantage_merchants m ON m.id=o.merchant_id
                WHERE o.status='PUBLISHED' AND m.status='ACTIVE' ORDER BY o.published_at DESC,o.id DESC""").fetchall()
            result = []
            for row in rows:
                if _offer_expired(row["expires_at"]):
                    continue
                item = dict(row)
                eligibility = _eligibility(con, user["client_id"], row)
                item["eligibility"] = {key: eligibility.get(key) for key in ("eligible", "reasons", "relationship_months", "income_verified_at")}
                item["monthly_installment_cents"] = (int(row["total_repayment_cents"]) + int(row["installment_count"]) - 1) // int(row["installment_count"])
                result.append(item)
        return {"items": result}

    @router.post("/api/advantage/offers/{offer_id}/applications", status_code=201)
    def apply_offer(offer_id: int, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with transaction() as con:
            offer = con.execute("SELECT * FROM advantage_offers WHERE id=? AND status='PUBLISHED'", (offer_id,)).fetchone()
            if not offer or _offer_expired(offer["expires_at"]):
                raise HTTPException(404, "Offer not available")
            eligibility = _eligibility(con, user["client_id"], offer)
            if not eligibility["eligible"]:
                raise HTTPException(409, {"message": "Customer does not meet offer conditions", "reasons": eligibility["reasons"]})
            reference = "ADV-" + uuid.uuid4().hex[:12].upper()
            try:
                cur = con.execute("INSERT INTO advantage_applications(reference,offer_id,client_id,eligibility_snapshot) VALUES(?,?,?,?)",
                                  (reference,offer_id,user["client_id"],json.dumps(eligibility,separators=(",",":"))))
            except Exception as exc:
                if "UNIQUE" in str(exc).upper():
                    raise HTTPException(409, "An application for this offer already exists") from exc
                raise
            aid = cur.lastrowid
            _event(con, "APPLICATION", aid, user["id"], "SUBMITTED", reference)
            audit(con, user["id"], "ADVANTAGE_APPLICATION_SUBMITTED", "ADVANTAGE_APPLICATION", aid, reference)
            notify_user(con, user["id"], "ADVANTAGE", "Application received", f"Your financing application {reference} was received.", "ADVANTAGE_APPLICATION", aid)
        return {"id": aid, "reference": reference, "status": "SUBMITTED"}

    @router.post("/api/advantage/applications/{application_id}/cancel")
    def cancel_application(application_id: int, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with transaction() as con:
            row = con.execute("SELECT id,status FROM advantage_applications WHERE id=? AND client_id=?", (application_id,user["client_id"])).fetchone()
            if not row or row["status"] not in ("SUBMITTED","IN_REVIEW"):
                raise HTTPException(409, "Application cannot be cancelled")
            changed = con.execute("UPDATE advantage_applications SET status='CANCELLED' WHERE id=? AND client_id=? AND status=?", (application_id,user["client_id"],row["status"]))
            if changed.rowcount != 1:
                raise HTTPException(409, "Application changed concurrently")
            _event(con, "APPLICATION", application_id, user["id"], "CANCELLED")
            audit(con, user["id"], "ADVANTAGE_APPLICATION_CANCELLED", "ADVANTAGE_APPLICATION", application_id)
        return {"id": application_id, "status": "CANCELLED"}

    @router.get("/api/advantage/applications")
    def customer_applications(user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with managed_connection() as con:
            return {"items": [dict(x) for x in con.execute("SELECT a.id,a.reference,a.status,a.created_at,a.reviewed_at,a.accepted_at,o.title AS offer_title,o.product_name,o.cash_price_cents,o.promotional_price_cents,o.down_payment_cents,o.total_repayment_cents,o.installment_count,o.first_due_days FROM advantage_applications a JOIN advantage_offers o ON o.id=a.offer_id WHERE a.client_id=? ORDER BY a.id DESC", (user["client_id"],)).fetchall()]}

    @router.get("/api/admin/advantage/applications")
    def list_applications(status: str | None = Query(default=None, pattern=r"^(SUBMITTED|IN_REVIEW|APPROVED|REJECTED|ACCEPTED|CANCELLED)$"), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), user=Depends(require_roles("ADMIN", "MANAGER"))):
        with managed_connection() as con:
            sql = "SELECT a.*,c.customer_number,c.first_name,c.last_name,o.title AS offer_title,o.offer_code FROM advantage_applications a JOIN clients c ON c.id=a.client_id JOIN advantage_offers o ON o.id=a.offer_id WHERE 1=1"
            args = []
            if user["role"] == "MANAGER":
                sql += " AND c.branch_id=?"; args.append(user.get("branch_id"))
            if status:
                sql += " AND a.status=?"; args.append(status)
            sql += " ORDER BY a.created_at DESC,a.id DESC LIMIT ? OFFSET ?"; args.extend([limit,offset])
            return {"items": [dict(x) for x in con.execute(sql,args).fetchall()], "limit": limit, "offset": offset}

    @router.post("/api/admin/advantage/applications/{application_id}/review")
    def review_application(application_id: int, body: ReviewIn, user=Depends(require_roles("ADMIN", "MANAGER"))):
        if user["role"] == "MANAGER" and body.decision != "IN_REVIEW":
            raise HTTPException(403, "Only bank administrators can approve or reject financing")
        with transaction() as con:
            row = con.execute("SELECT a.*,c.branch_id FROM advantage_applications a JOIN clients c ON c.id=a.client_id WHERE a.id=?", (application_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Application not found")
            _branch_guard(user, {"branch_id": row["branch_id"]})
            if row["status"] not in ("SUBMITTED", "IN_REVIEW"):
                raise HTTPException(409, "Application is no longer reviewable")
            changed = con.execute("UPDATE advantage_applications SET status=?,reviewed_by=?,review_note=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND status=?", (body.decision,user["id"],body.review_note.strip(),application_id,row["status"]))
            if changed.rowcount != 1:
                raise HTTPException(409, "Application was changed by another reviewer")
            _event(con, "APPLICATION", application_id, user["id"], body.decision, body.review_note)
            audit(con, user["id"], "ADVANTAGE_APPLICATION_REVIEWED", "ADVANTAGE_APPLICATION", application_id, body.decision)
            if body.decision in ("APPROVED", "REJECTED"):
                notify_client_users(con, row["client_id"], "ADVANTAGE", "Financing application updated", f"Your application status is {body.decision}.", "ADVANTAGE_APPLICATION", application_id)
        return {"id": application_id, "status": body.decision}

    @router.post("/api/advantage/applications/{application_id}/accept", status_code=201)
    def accept_application(application_id: int, body: AcceptIn, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with transaction() as con:
            row = con.execute("""SELECT a.*,o.merchant_id,o.cash_price_cents,o.promotional_price_cents,o.down_payment_cents,o.total_repayment_cents,o.installment_count,o.first_due_days,m.status AS merchant_status
                FROM advantage_applications a JOIN advantage_offers o ON o.id=a.offer_id JOIN advantage_merchants m ON m.id=o.merchant_id
                WHERE a.id=? AND a.client_id=?""", (application_id,user["client_id"])).fetchone()
            if not row or row["status"] != "APPROVED" or row["merchant_status"] != "ACTIVE":
                raise HTTPException(409, "Application is not approved or merchant is unavailable")
            consume_step_up_totp(con, user["id"], body.totp_code)
            accepted_change = con.execute("UPDATE advantage_applications SET status='ACCEPTED',accepted_at=CURRENT_TIMESTAMP WHERE id=? AND client_id=? AND status='APPROVED'", (application_id,user["client_id"]))
            if accepted_change.rowcount != 1:
                raise HTTPException(409, "Application was already accepted or changed concurrently")
            principal = int(row["promotional_price_cents"]) - int(row["down_payment_cents"])
            if principal <= 0:
                raise HTTPException(409, "Invalid financing principal")
            contract_no = "ADV-CN-" + uuid.uuid4().hex[:12].upper()
            accepted_at = datetime.now(timezone.utc)
            initial_status = "PENDING_DOWN_PAYMENT" if int(row["down_payment_cents"]) > 0 else "ACTIVE"
            initial_servicing_status = "AWAITING_DOWN_PAYMENT" if int(row["down_payment_cents"]) > 0 else "READY_TO_DISBURSE"
            cur = con.execute("""INSERT INTO advantage_contracts(contract_number,application_id,client_id,merchant_id,cash_price_cents,promotional_price_cents,down_payment_cents,principal_cents,total_repayment_cents,installment_count,status,accepted_at,servicing_status)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (contract_no,application_id,user["client_id"],row["merchant_id"],row["cash_price_cents"],row["promotional_price_cents"],row["down_payment_cents"],principal,row["total_repayment_cents"],row["installment_count"],initial_status,accepted_at.isoformat(),initial_servicing_status))
            contract_id = cur.lastrowid
            first_due = (accepted_at.date() + timedelta(days=int(row["first_due_days"])))
            total = int(row["total_repayment_cents"]); count = int(row["installment_count"])
            base, remainder = divmod(total,count)
            for index in range(count):
                due = _month_add(first_due,index)
                amount = base + (1 if index < remainder else 0)
                con.execute("INSERT INTO advantage_installments(contract_id,installment_number,due_at,amount_cents) VALUES(?,?,?,?)", (contract_id,index+1,due.isoformat(),amount))
            _event(con, "APPLICATION", application_id, user["id"], "ACCEPTED", contract_no)
            _event(con, "CONTRACT", contract_id, user["id"], "CREATED", contract_no)
            audit(con, user["id"], "ADVANTAGE_CONTRACT_ACCEPTED", "ADVANTAGE_CONTRACT", contract_id, contract_no)
            notify_user(con, user["id"], "ADVANTAGE", "Financing contract created", f"Your contract {contract_no} is ready.", "ADVANTAGE_CONTRACT", contract_id)
        return {"id": contract_id, "contract_number": contract_no, "status": initial_status, "principal_cents": principal, "down_payment_cents": int(row["down_payment_cents"]), "total_repayment_cents": total, "installments": count}

    def _servicing_journal(con, operation_id: int, contract_id: int, entries: list[tuple[str, str, int]]):
        debit = sum(amount for _, side, amount in entries if side == "DEBIT")
        credit = sum(amount for _, side, amount in entries if side == "CREDIT")
        if len(entries) < 2 or debit <= 0 or debit != credit:
            raise HTTPException(500, "Financing subledger journal is not balanced")
        reference = "ADV-JR-" + uuid.uuid4().hex[:14].upper()
        cur = con.execute(
            "INSERT INTO advantage_servicing_journals(operation_id,contract_id,reference,currency) VALUES(?,?,?,'DZD')",
            (operation_id, contract_id, reference),
        )
        con.executemany(
            "INSERT INTO advantage_servicing_entries(journal_id,account_code,side,amount_cents) VALUES(?,?,?,?)",
            [(cur.lastrowid, code, side, amount) for code, side, amount in entries],
        )
        return reference

    def _servicing_operation(con, contract_id: int, operation_type: str, amount: int, external_reference: str,
                             idempotency_key: str, fingerprint: str, actor_id: int, source_account_id=None):
        reference = "ADV-OP-" + uuid.uuid4().hex[:14].upper()
        try:
            cur = con.execute(
                """INSERT INTO advantage_servicing_operations
               (contract_id,operation_type,amount_cents,reference,external_reference,idempotency_key,request_hash,source_account_id,actor_user_id)
               VALUES(?,?,?,?,?,?,?,?,?)""",
                (contract_id, operation_type, amount, reference, external_reference, idempotency_key,
                 fingerprint, source_account_id, actor_id),
            )
        except Exception as exc:
            message = str(exc).lower()
            if "unique" in message or "duplicate" in message:
                raise HTTPException(409, "Idempotency key or external reference has already been recorded") from exc
            raise
        return cur.lastrowid, reference

    def _finalize_servicing_result(con, operation_id: int, result: dict):
        con.execute("INSERT INTO advantage_servicing_results(operation_id,result_payload) VALUES(?,?)",
                    (operation_id, json.dumps(result, separators=(",", ":"), sort_keys=True)))

    def _ensure_servicing_key_available(con, key: str):
        # Core banking transfers and servicing actions share the same client-supplied
        # idempotency namespace. Fail clearly instead of reaching a late UNIQUE error.
        if (con.execute("SELECT 1 FROM transactions WHERE idempotency_key=?", (key,)).fetchone()
                or con.execute("SELECT 1 FROM approval_requests WHERE idempotency_key=?", (key,)).fetchone()):
            raise HTTPException(409, "Idempotency key has already been reserved by another banking operation")

    def _existing_servicing_operation(con, key: str, actor_id: int, fingerprint: str):
        existing = con.execute("SELECT * FROM advantage_servicing_operations WHERE idempotency_key=?", (key,)).fetchone()
        if not existing:
            return None
        if int(existing["actor_user_id"]) != int(actor_id) or existing["request_hash"] != fingerprint:
            raise HTTPException(409, "Idempotency key is already used for a different request or actor")
        stored = con.execute("SELECT result_payload FROM advantage_servicing_results WHERE operation_id=?", (existing["id"],)).fetchone()
        if not stored:
            raise HTTPException(409, "The original servicing operation has no committed result snapshot")
        result = json.loads(stored["result_payload"])
        result["replayed"] = True
        return result

    @router.post("/api/admin/advantage/contracts/{contract_id}/down-payment/confirm")
    def confirm_down_payment(contract_id: int, body: DownPaymentConfirmationIn, user=Depends(require_roles("ADMIN"))):
        external = body.external_reference.strip()
        fingerprint = hashlib.sha256(f"DOWN_PAYMENT|{contract_id}|{external}".encode()).hexdigest()
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            old = _existing_servicing_operation(con, body.idempotency_key, user["id"], fingerprint)
            if old:
                return old
            _ensure_servicing_key_available(con, body.idempotency_key)
            suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
            contract = con.execute("SELECT * FROM advantage_contracts WHERE id=?" + suffix, (contract_id,)).fetchone()
            if not contract:
                raise HTTPException(404, "Financing contract not found")
            if contract["servicing_status"] != "AWAITING_DOWN_PAYMENT" or int(contract["down_payment_cents"]) <= 0:
                raise HTTPException(409, "Contract is not awaiting a down payment")
            if con.execute("SELECT 1 FROM advantage_servicing_operations WHERE external_reference=?", (external,)).fetchone():
                raise HTTPException(409, "External payment reference has already been recorded")
            consume_step_up_totp(con, user["id"], body.totp_code)
            operation_id, reference = _servicing_operation(
                con, contract_id, "DOWN_PAYMENT_CONFIRMATION", int(contract["down_payment_cents"]), external,
                body.idempotency_key, fingerprint, user["id"])
            changed = con.execute("""UPDATE advantage_contracts SET servicing_status='READY_TO_DISBURSE',
                down_payment_confirmed_at=CURRENT_TIMESTAMP,down_payment_reference=?
                WHERE id=? AND servicing_status='AWAITING_DOWN_PAYMENT'""", (external, contract_id))
            if changed.rowcount != 1:
                raise HTTPException(409, "Contract state changed while confirming the down payment")
            _event(con, "CONTRACT", contract_id, user["id"], "DOWN_PAYMENT_CONFIRMED", external)
            audit(con, user["id"], "ADVANTAGE_DOWN_PAYMENT_CONFIRMED", "ADVANTAGE_CONTRACT", contract_id, reference)
            result = {"id": operation_id, "reference": reference, "status": "CONFIRMED", "operation_type": "DOWN_PAYMENT_CONFIRMATION",
                      "amount_cents": int(contract["down_payment_cents"]), "servicing_status": "READY_TO_DISBURSE", "replayed": False}
            _finalize_servicing_result(con, operation_id, result)
        return result

    @router.post("/api/admin/advantage/contracts/{contract_id}/disburse")
    def disburse_contract(contract_id: int, body: DisbursementIn, user=Depends(require_roles("ADMIN"))):
        external = body.external_reference.strip()
        fingerprint = hashlib.sha256(f"DISBURSEMENT|{contract_id}|{external}".encode()).hexdigest()
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            old = _existing_servicing_operation(con, body.idempotency_key, user["id"], fingerprint)
            if old:
                return old
            _ensure_servicing_key_available(con, body.idempotency_key)
            contract = con.execute("""SELECT c.*,m.status AS merchant_status,a.status AS settlement_status,a.currency AS settlement_currency
                FROM advantage_contracts c JOIN advantage_merchants m ON m.id=c.merchant_id
                JOIN accounts a ON a.id=m.settlement_account_id WHERE c.id=?""" + (" FOR UPDATE OF c, m, a" if DB_BACKEND == "postgresql" else ""), (contract_id,)).fetchone()
            if not contract:
                raise HTTPException(404, "Financing contract not found")
            if contract["servicing_status"] != "READY_TO_DISBURSE":
                raise HTTPException(409, "Contract is not ready for disbursement")
            if contract["merchant_status"] != "ACTIVE" or contract["settlement_status"] != "ACTIVE" or contract["settlement_currency"] != "DZD":
                raise HTTPException(409, "Verified merchant and active DZD settlement account are required")
            if con.execute("SELECT 1 FROM advantage_servicing_operations WHERE external_reference=?", (external,)).fetchone():
                raise HTTPException(409, "External payment reference has already been recorded")
            amount = int(contract["principal_cents"])
            if amount <= 0:
                raise HTTPException(409, "Invalid financing principal")
            consume_step_up_totp(con, user["id"], body.totp_code)
            operation_id, reference = _servicing_operation(
                con, contract_id, "DISBURSEMENT", amount, external, body.idempotency_key,
                fingerprint, user["id"])
            journal_ref = _servicing_journal(con, operation_id, contract_id, [
                ("FINANCING_RECEIVABLE", "DEBIT", amount),
                ("BANK_SETTLEMENT_ASSET", "CREDIT", amount),
            ])
            changed = con.execute("""UPDATE advantage_contracts SET status='ACTIVE',servicing_status='ACTIVE',
                disbursed_at=CURRENT_TIMESTAMP,disbursement_reference=?
                WHERE id=? AND servicing_status='READY_TO_DISBURSE'""", (external, contract_id))
            if changed.rowcount != 1:
                raise HTTPException(409, "Contract state changed during disbursement")
            _event(con, "CONTRACT", contract_id, user["id"], "DISBURSED", f"{reference};journal={journal_ref}")
            audit(con, user["id"], "ADVANTAGE_CONTRACT_DISBURSED", "ADVANTAGE_CONTRACT", contract_id, reference)
            notify_client_users(con, int(contract["client_id"]), "ADVANTAGE", "Financing disbursed",
                                f"Your financing contract {contract['contract_number']} has been disbursed.",
                                "ADVANTAGE_CONTRACT", contract_id)
            result = {"id": operation_id, "reference": reference, "journal_reference": journal_ref,
                      "status": "CONFIRMED", "operation_type": "DISBURSEMENT", "amount_cents": amount,
                      "servicing_status": "ACTIVE", "replayed": False}
            _finalize_servicing_result(con, operation_id, result)
        return result

    @router.post("/api/advantage/contracts/{contract_id}/repayments", status_code=201)
    def repay_contract(contract_id: int, body: RepaymentIn, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        fingerprint = hashlib.sha256(
            f"REPAYMENT|{contract_id}|{body.source_account_id}|{body.amount_cents}|{int(body.settle_early)}".encode()
        ).hexdigest()
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            old = _existing_servicing_operation(con, body.idempotency_key, user["id"], fingerprint)
            if old:
                return {**old, "replayed": True}
            _ensure_servicing_key_available(con, body.idempotency_key)
            suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
            contract = con.execute("SELECT * FROM advantage_contracts WHERE id=? AND client_id=?" + suffix,
                                   (contract_id, user["client_id"])).fetchone()
            if not contract:
                raise HTTPException(404, "Financing contract not found")
            if contract["servicing_status"] != "ACTIVE" or not contract["disbursed_at"]:
                raise HTTPException(409, "Only a disbursed active contract can receive repayments")
            account = lock_account(con, body.source_account_id)
            if not account or int(account["client_id"]) != int(user["client_id"]):
                raise HTTPException(404, "Funding account not found")
            if account["status"] != "ACTIVE" or account["currency"] != "DZD":
                raise HTTPException(409, "An active DZD customer account is required")
            con.execute("UPDATE advantage_installments SET status='OVERDUE' WHERE contract_id=? AND due_at<? AND status IN ('DUE','PARTIAL') AND paid_cents<amount_cents", (contract_id, datetime.now(timezone.utc).date().isoformat()))
            installments = con.execute(
                "SELECT * FROM advantage_installments WHERE contract_id=? ORDER BY due_at,installment_number" + suffix,
                (contract_id,),
            ).fetchall()
            remaining = {int(row["id"]): int(row["amount_cents"]) - int(row["paid_cents"]) for row in installments}
            total_outstanding = sum(remaining.values())
            if total_outstanding <= 0:
                raise HTTPException(409, "Contract has no outstanding balance")
            today = datetime.now(timezone.utc).date().isoformat()
            due_rows = [row for row in installments if row["due_at"] <= today and remaining[int(row["id"])] > 0]
            if body.settle_early:
                if body.amount_cents != total_outstanding:
                    raise HTTPException(409, "Early settlement must equal the exact outstanding balance")
                selected_rows = [row for row in installments if remaining[int(row["id"])] > 0]
                operation_type = "EARLY_SETTLEMENT"
            else:
                due_total = sum(remaining[int(row["id"])] for row in due_rows)
                if due_total <= 0:
                    raise HTTPException(409, "No installment is due yet; use early settlement to pay off the contract")
                if body.amount_cents > due_total:
                    raise HTTPException(400, "Regular repayment cannot exceed currently due installments")
                selected_rows = due_rows
                operation_type = "REPAYMENT"
            if body.amount_cents > total_outstanding:
                raise HTTPException(400, "Repayment exceeds contract outstanding balance")
            if int(account["balance_cents"]) < body.amount_cents:
                raise HTTPException(400, "Insufficient account balance")
            consume_step_up_totp(con, user["id"], body.totp_code)
            changed_balance = con.execute(
                "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 WHERE id=? AND status='ACTIVE' AND balance_cents>=?",
                (body.amount_cents, account["id"], body.amount_cents),
            )
            if changed_balance.rowcount != 1:
                raise HTTPException(409, "Account balance changed; retry with a new authenticator code")
            operation_id, reference = _servicing_operation(
                con, contract_id, operation_type, body.amount_cents, "", body.idempotency_key,
                fingerprint, user["id"], body.source_account_id)
            tx_reference = "TX-ADV-" + uuid.uuid4().hex[:12].upper()
            tx_cur = con.execute("""INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,
                description,idempotency_key,request_hash,created_by) VALUES(?,?,?,?,?,?,?,?,?)""",
                (tx_reference, "ADVANTAGE_REPAYMENT", body.source_account_id, body.amount_cents, "COMPLETED",
                 f"SEREVA Advantage {operation_type.lower()} {contract['contract_number']}",
                 body.idempotency_key, fingerprint, user["id"]))
            post_ledger(con, tx_cur.lastrowid, [
                (body.source_account_id, "CUSTOMER_LIABILITY", "DEBIT", body.amount_cents),
                (None, "BANK_CLEARING", "CREDIT", body.amount_cents),
            ])
            unallocated = body.amount_cents
            allocations = []
            for row in selected_rows:
                installment_id = int(row["id"])
                take = min(unallocated, remaining[installment_id])
                if take <= 0:
                    continue
                new_paid = int(row["paid_cents"]) + take
                status = "PAID" if new_paid == int(row["amount_cents"]) else ("OVERDUE" if row["due_at"] < today else "PARTIAL")
                update = con.execute("UPDATE advantage_installments SET paid_cents=?,status=? WHERE id=? AND paid_cents=?",
                                     (new_paid, status, installment_id, row["paid_cents"]))
                if update.rowcount != 1:
                    raise HTTPException(409, "Installment changed concurrently; the repayment was rolled back")
                con.execute("INSERT INTO advantage_repayment_allocations(operation_id,installment_id,amount_cents) VALUES(?,?,?)",
                            (operation_id, installment_id, take))
                allocations.append({"installment_number": int(row["installment_number"]), "amount_cents": take,
                                    "paid_cents": new_paid, "status": status})
                unallocated -= take
                if unallocated == 0:
                    break
            if unallocated != 0:
                raise HTTPException(500, "Repayment allocation did not reconcile to the requested amount")
            journal_ref = _servicing_journal(con, operation_id, contract_id, [
                ("CUSTOMER_DEPOSIT_LIABILITY", "DEBIT", body.amount_cents),
                ("FINANCING_RECEIVABLE", "CREDIT", body.amount_cents),
            ])
            outstanding_after = total_outstanding - body.amount_cents
            if outstanding_after == 0:
                con.execute("UPDATE advantage_contracts SET status='PAID',servicing_status='PAID' WHERE id=? AND servicing_status='ACTIVE'", (contract_id,))
                _event(con, "CONTRACT", contract_id, user["id"], "PAID_IN_FULL", reference)
            _event(con, "CONTRACT", contract_id, user["id"], operation_type, f"{reference};amount_cents={body.amount_cents}")
            audit(con, user["id"], "ADVANTAGE_REPAYMENT_POSTED", "ADVANTAGE_CONTRACT", contract_id,
                  f"operation={reference};transaction={tx_reference};journal={journal_ref}")
            notify_user(con, user["id"], "ADVANTAGE", "Repayment received",
                        f"A repayment of {body.amount_cents / 100:.2f} DZD was applied to {contract['contract_number']}.",
                        "ADVANTAGE_CONTRACT", contract_id)
            result = {"id": operation_id, "reference": reference, "transaction_reference": tx_reference,
                      "journal_reference": journal_ref, "operation_type": operation_type,
                      "amount_cents": body.amount_cents, "outstanding_cents": outstanding_after,
                      "allocations": allocations, "servicing_status": "PAID" if outstanding_after == 0 else "ACTIVE",
                      "replayed": False}
            _finalize_servicing_result(con, operation_id, result)
        return result

    @router.get("/api/advantage/contracts/{contract_id}/repayments")
    def customer_repayments(contract_id: int, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with managed_connection() as con:
            owned = con.execute("SELECT id FROM advantage_contracts WHERE id=? AND client_id=?", (contract_id, user["client_id"])).fetchone()
            if not owned:
                raise HTTPException(404, "Financing contract not found")
            rows = con.execute("""SELECT o.id,o.operation_type,o.amount_cents,o.reference,o.created_at,
                j.reference AS journal_reference FROM advantage_servicing_operations o
                LEFT JOIN advantage_servicing_journals j ON j.operation_id=o.id
                WHERE o.contract_id=? AND o.operation_type IN ('REPAYMENT','EARLY_SETTLEMENT') ORDER BY o.id DESC""", (contract_id,)).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["allocations"] = [dict(x) for x in con.execute("""SELECT a.amount_cents,i.installment_number
                    FROM advantage_repayment_allocations a JOIN advantage_installments i ON i.id=a.installment_id
                    WHERE a.operation_id=? ORDER BY i.installment_number""", (row["id"],)).fetchall()]
                reversal = con.execute("SELECT id,reference,amount_cents,reason,created_at FROM advantage_repayment_reversals WHERE original_operation_id=?", (row["id"],)).fetchone()
                item["reversal"] = dict(reversal) if reversal else None
                items.append(item)
        return {"items": items}

    @router.get("/api/admin/advantage/contracts")
    def admin_contracts(user=Depends(require_roles("ADMIN")), limit: int = Query(100, ge=1, le=300)):
        with managed_connection() as con:
            rows = con.execute("""SELECT c.id,c.contract_number,c.client_id,c.merchant_id,c.principal_cents,c.total_repayment_cents,
                c.down_payment_cents,c.servicing_status,c.down_payment_reference,c.disbursement_reference,c.accepted_at,c.disbursed_at,
                cl.customer_number,cl.first_name,cl.last_name,m.legal_name AS merchant_name,
                COALESCE((SELECT SUM(i.amount_cents-i.paid_cents) FROM advantage_installments i WHERE i.contract_id=c.id),0) AS outstanding_cents
                FROM advantage_contracts c JOIN clients cl ON cl.id=c.client_id JOIN advantage_merchants m ON m.id=c.merchant_id
                ORDER BY c.id DESC LIMIT ?""", (limit,)).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/advantage/contracts")
    def customer_contracts(user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with managed_connection() as con:
            contracts = [dict(x) for x in con.execute("SELECT * FROM advantage_contracts WHERE client_id=? ORDER BY id DESC", (user["client_id"],)).fetchall()]
            today = datetime.now(timezone.utc).date().isoformat()
            for contract in contracts:
                contract["installments"] = [dict(x) for x in con.execute("SELECT installment_number,due_at,amount_cents,paid_cents,status FROM advantage_installments WHERE contract_id=? ORDER BY installment_number", (contract["id"],)).fetchall()]
                for installment in contract["installments"]:
                    if installment["due_at"] < today and installment["status"] in ("DUE", "PARTIAL") and int(installment["paid_cents"]) < int(installment["amount_cents"]):
                        installment["status"] = "OVERDUE"
                contract["outstanding_cents"] = sum(int(item["amount_cents"]) - int(item["paid_cents"]) for item in contract["installments"])
        return {"items": contracts}

    return router
