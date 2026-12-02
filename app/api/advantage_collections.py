"""Customer-consented Advantage collections, retries, and repayment reversals.

This module only debits an internal SEREVA DZD account after an explicit customer
mandate. It does not connect to external bank rails or payment processors.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import Field, field_validator

from app.database import DB_BACKEND, managed_connection, transaction
from app.repositories.accounts import lock_account
from app.repositories.transactions import lock_idempotency_key
from app.schemas.requests import StrictRequestModel
from app.services.ledger import post_ledger

MANDATE_VERSION = "SEREVA_ADVANTAGE_COLLECTION_MANDATE_V1"
MANDATE_RETRY_DELAYS_DAYS = (1, 3, 7)
MAX_COLLECTION_ATTEMPTS = 4  # initial attempt + three bounded retries


class CollectionMandateIn(StrictRequestModel):
    source_account_id: int = Field(gt=0)
    maximum_amount_cents: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(pattern=r"^[0-9]{6}$")

    @field_validator("idempotency_key")
    @classmethod
    def clean_key(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Idempotency key cannot be blank")
        return value


class CollectionRunIn(StrictRequestModel):
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("idempotency_key")
    @classmethod
    def clean_key(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Idempotency key cannot be blank")
        return value


class CollectionScheduleIn(StrictRequestModel):
    enabled: bool
    run_hour_utc: int = Field(ge=0, le=23)


class ReversalIn(StrictRequestModel):
    reason: str = Field(min_length=8, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(pattern=r"^[0-9]{6}$")

    @field_validator("reason", "idempotency_key")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value


def _fingerprint(value: dict) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _row_dict(row):
    return dict(row) if row else None


def _idempotency_collision(con, key: str) -> bool:
    checks = (
        ("transactions", "idempotency_key"),
        ("approval_requests", "idempotency_key"),
        ("advantage_servicing_operations", "idempotency_key"),
        ("advantage_statement_batches", "idempotency_key"),
        ("advantage_collection_runs", "idempotency_key"),
        ("advantage_collection_mandates", "idempotency_key"),
        ("advantage_repayment_reversals", "idempotency_key"),
    )
    for table, column in checks:
        if con.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (key,)).fetchone():
            return True
    return False


def _service_operation(con, contract_id: int, amount_cents: int, idempotency_key: str,
                       request_hash: str, actor_id: int, source_account_id: int):
    reference = "ADV-OP-" + uuid.uuid4().hex[:14].upper()
    cur = con.execute(
        """INSERT INTO advantage_servicing_operations
        (contract_id,operation_type,amount_cents,reference,external_reference,idempotency_key,
         request_hash,source_account_id,actor_user_id)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (contract_id, "REPAYMENT", amount_cents, reference, "", idempotency_key,
         request_hash, source_account_id, actor_id),
    )
    return int(cur.lastrowid), reference


def _service_journal(con, operation_id: int, contract_id: int, amount_cents: int) -> str:
    reference = "ADV-JR-" + uuid.uuid4().hex[:14].upper()
    cur = con.execute(
        "INSERT INTO advantage_servicing_journals(operation_id,contract_id,reference,currency) VALUES(?,?,?,'DZD')",
        (operation_id, contract_id, reference),
    )
    con.executemany(
        "INSERT INTO advantage_servicing_entries(journal_id,account_code,side,amount_cents) VALUES(?,?,?,?)",
        [
            (cur.lastrowid, "CUSTOMER_DEPOSIT_LIABILITY", "DEBIT", amount_cents),
            (cur.lastrowid, "FINANCING_RECEIVABLE", "CREDIT", amount_cents),
        ],
    )
    return reference


def build_advantage_collections_router(current_user, require_roles, audit, notify_client_users,
                                       consume_step_up_totp):
    router = APIRouter(tags=["Advantage collections and reversals"])

    @router.get("/api/admin/advantage/collections/schedule")
    def collection_schedule(user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            row = con.execute(
                "SELECT s.*,u.username AS scheduled_by_username FROM advantage_collection_schedules s "
                "LEFT JOIN users u ON u.id=s.scheduled_by_user_id WHERE s.id=1"
            ).fetchone()
        return {"schedule": _row_dict(row), "worker_required": True,
                "worker_token_configured": len(os.getenv("BANKSERVICES_COLLECTION_WORKER_TOKEN", "")) >= 32}

    @router.put("/api/admin/advantage/collections/schedule")
    def update_collection_schedule(body: CollectionScheduleIn, user=Depends(require_roles("ADMIN"))):
        with transaction() as con:
            con.execute(
                "UPDATE advantage_collection_schedules SET enabled=?,run_hour_utc=?,scheduled_by_user_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (1 if body.enabled else 0, body.run_hour_utc, user["id"]),
            )
            audit(con, user["id"], "ADVANTAGE_COLLECTION_SCHEDULE_UPDATED", "ADVANTAGE_COLLECTION_SCHEDULE", 1,
                  f"enabled={int(body.enabled)};run_hour_utc={body.run_hour_utc}")
            row = con.execute("SELECT * FROM advantage_collection_schedules WHERE id=1").fetchone()
        return {"schedule": _row_dict(row), "worker_required": True}

    @router.get("/api/advantage/contracts/{contract_id}/collection-mandate")
    def customer_mandate(contract_id: int, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with managed_connection() as con:
            contract = con.execute(
                "SELECT id FROM advantage_contracts WHERE id=? AND client_id=?",
                (contract_id, user["client_id"]),
            ).fetchone()
            if not contract:
                raise HTTPException(404, "Financing contract not found")
            row = con.execute(
                """SELECT m.id,m.contract_id,m.source_account_id,a.account_number AS source_account_number,
                   m.status,m.maximum_amount_cents,m.currency,m.consent_version,m.consented_at,m.expires_at,
                   m.revoked_at,m.revocation_reason,m.created_at
                   FROM advantage_collection_mandates m JOIN accounts a ON a.id=m.source_account_id
                   WHERE m.contract_id=? ORDER BY m.id DESC LIMIT 1""",
                (contract_id,),
            ).fetchone()
        return {"item": _row_dict(row)}

    @router.post("/api/advantage/contracts/{contract_id}/collection-mandate", status_code=201)
    def create_customer_mandate(contract_id: int, body: CollectionMandateIn, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        request_hash = _fingerprint({
            "contract_id": contract_id,
            "client_id": int(user["client_id"]),
            "source_account_id": body.source_account_id,
            "maximum_amount_cents": body.maximum_amount_cents,
            "consent_version": MANDATE_VERSION,
        })
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            existing = con.execute(
                "SELECT id,request_hash,created_by_user_id,result_payload FROM advantage_collection_mandates WHERE idempotency_key=?",
                (body.idempotency_key,),
            ).fetchone()
            if existing:
                if int(existing["created_by_user_id"]) != int(user["id"]) or existing["request_hash"] != request_hash:
                    raise HTTPException(409, "Idempotency key was already used for a different mandate request")
                result = json.loads(existing["result_payload"])
                result["id"] = int(existing["id"])
                result["replayed"] = True
                return result
            if _idempotency_collision(con, body.idempotency_key):
                raise HTTPException(409, "Idempotency key is already reserved by another banking operation")
            suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
            contract = con.execute(
                "SELECT * FROM advantage_contracts WHERE id=? AND client_id=?" + suffix,
                (contract_id, user["client_id"]),
            ).fetchone()
            if not contract:
                raise HTTPException(404, "Financing contract not found")
            if contract["servicing_status"] != "ACTIVE" or not contract["disbursed_at"]:
                raise HTTPException(409, "Collection mandates are available only for disbursed active contracts")
            account = lock_account(con, body.source_account_id)
            if not account or int(account["client_id"]) != int(user["client_id"]):
                raise HTTPException(404, "Funding account not found")
            if account["status"] != "ACTIVE" or account["currency"] != "DZD":
                raise HTTPException(409, "An active DZD customer account is required")
            installment = con.execute(
                "SELECT MAX(amount_cents) AS maximum_installment FROM advantage_installments WHERE contract_id=?",
                (contract_id,),
            ).fetchone()
            required_cap = int(installment["maximum_installment"] or 0)
            if body.maximum_amount_cents < required_cap:
                raise HTTPException(400, "Mandate limit must cover at least one full scheduled installment")
            active = con.execute(
                "SELECT id FROM advantage_collection_mandates WHERE contract_id=? AND status='ACTIVE'",
                (contract_id,),
            ).fetchone()
            if active:
                raise HTTPException(409, "An active collection mandate already exists; revoke it before creating another")
            consume_step_up_totp(con, user["id"], body.totp_code)
            consent_text = (
                f"I authorize SEREVA to debit my selected active DZD account for matured unpaid "
                f"installments under contract {contract['contract_number']}, up to "
                f"{body.maximum_amount_cents / 100:.2f} DZD per collection attempt. Only due unpaid "
                "installments may be collected. I may revoke this mandate at any time; revocation "
                "stops future automated attempts but does not waive amounts already due."
            )
            consent_hash = hashlib.sha256(consent_text.encode("utf-8")).hexdigest()
            now = datetime.now(timezone.utc)
            expires_at = (now + timedelta(days=365)).isoformat()
            result = {
                "contract_id": contract_id,
                "source_account_id": body.source_account_id,
                "status": "ACTIVE",
                "maximum_amount_cents": body.maximum_amount_cents,
                "currency": "DZD",
                "consent_version": MANDATE_VERSION,
                "consent_hash": consent_hash,
                "consented_at": now.isoformat(),
                "expires_at": expires_at,
                "replayed": False,
            }
            cur = con.execute(
                """INSERT INTO advantage_collection_mandates
                (contract_id,client_id,source_account_id,status,maximum_amount_cents,currency,
                 consent_version,consent_text_snapshot,consent_hash,idempotency_key,request_hash,
                 result_payload,created_by_user_id,consented_at,expires_at)
                VALUES(?,?,?,'ACTIVE',?,'DZD',?,?,?,?,?,?,?,?,?)""",
                (contract_id, user["client_id"], body.source_account_id, body.maximum_amount_cents,
                 MANDATE_VERSION, consent_text, consent_hash, body.idempotency_key, request_hash,
                 json.dumps(result, sort_keys=True, separators=(",", ":")), user["id"], now.isoformat(), expires_at),
            )
            mandate_id = int(cur.lastrowid)
            con.execute(
                "INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('CONTRACT',?,?,?,?)",
                (contract_id, user["id"], "COLLECTION_MANDATE_CREATED", f"mandate={mandate_id};consent={consent_hash}"),
            )
            audit(con, user["id"], "ADVANTAGE_COLLECTION_MANDATE_CREATED", "ADVANTAGE_CONTRACT", contract_id,
                  f"mandate={mandate_id};account={body.source_account_id};maximum_cents={body.maximum_amount_cents}")
        return {**result, "id": mandate_id}

    @router.delete("/api/advantage/contracts/{contract_id}/collection-mandate")
    def revoke_customer_mandate(contract_id: int, user=Depends(current_user)):
        if user["role"] != "CUSTOMER" or not user.get("client_id"):
            raise HTTPException(403, "Customer account required")
        with transaction() as con:
            row = con.execute(
                "SELECT id,status FROM advantage_collection_mandates WHERE contract_id=? AND client_id=? ORDER BY id DESC LIMIT 1",
                (contract_id, user["client_id"]),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Collection mandate not found")
            resulting_status = row["status"]
            if row["status"] == "ACTIVE":
                con.execute(
                    "UPDATE advantage_collection_mandates SET status='REVOKED',revoked_at=CURRENT_TIMESTAMP,revocation_reason='CUSTOMER_REQUEST' WHERE id=? AND status='ACTIVE'",
                    (row["id"],),
                )
                con.execute(
                    "INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('CONTRACT',?,?,?,?)",
                    (contract_id, user["id"], "COLLECTION_MANDATE_REVOKED", f"mandate={row['id']}"),
                )
                audit(con, user["id"], "ADVANTAGE_COLLECTION_MANDATE_REVOKED", "ADVANTAGE_CONTRACT", contract_id,
                      f"mandate={row['id']}")
                resulting_status = "REVOKED"
        return {"id": int(row["id"]), "status": resulting_status}

    @router.get("/api/admin/advantage/collections/mandates")
    def admin_mandates(limit: int = Query(100, ge=1, le=300), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                """SELECT m.id,m.contract_id,m.client_id,m.source_account_id,m.status,m.maximum_amount_cents,
                   m.currency,m.consent_version,m.consented_at,m.expires_at,m.revoked_at,c.contract_number,
                   cl.customer_number,cl.first_name,cl.last_name,a.account_number
                   FROM advantage_collection_mandates m JOIN advantage_contracts c ON c.id=m.contract_id
                   JOIN clients cl ON cl.id=m.client_id JOIN accounts a ON a.id=m.source_account_id
                   ORDER BY m.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.post("/api/admin/advantage/collections/run", status_code=201)
    def run_collections(body: CollectionRunIn, user=Depends(require_roles("ADMIN"))):
        today = datetime.now(timezone.utc).date()
        now = datetime.now(timezone.utc)
        request_hash = _fingerprint({"run_date": today.isoformat(), "scope": "DUE_ACTIVE_MANDATES"})
        run_reference = "ADV-COL-RUN-" + uuid.uuid4().hex[:16].upper()
        results: list[dict] = []
        attempted = succeeded = failed = skipped = considered = 0
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            prior = con.execute(
                "SELECT actor_user_id,request_hash,result_payload FROM advantage_collection_runs WHERE idempotency_key=?",
                (body.idempotency_key,),
            ).fetchone()
            if prior:
                if int(prior["actor_user_id"]) != int(user["id"]) or prior["request_hash"] != request_hash:
                    raise HTTPException(409, "Collection run key was already used for a different run")
                result = json.loads(prior["result_payload"])
                result["replayed"] = True
                return result
            if _idempotency_collision(con, body.idempotency_key):
                raise HTTPException(409, "Idempotency key is already reserved by another banking operation")

            con.execute(
                "UPDATE advantage_collection_mandates SET status='EXPIRED',revoked_at=CURRENT_TIMESTAMP,revocation_reason='EXPIRED' WHERE status='ACTIVE' AND expires_at<=?",
                (now.isoformat(),),
            )
            candidates = con.execute(
                """SELECT c.id FROM advantage_contracts c JOIN advantage_collection_mandates m
                   ON m.contract_id=c.id WHERE c.servicing_status='ACTIVE' AND c.disbursed_at IS NOT NULL
                   AND m.status='ACTIVE' AND m.expires_at>? ORDER BY c.id LIMIT 500""",
                (now.isoformat(),),
            ).fetchall()
            considered = len(candidates)
            for candidate in candidates:
                contract_id = int(candidate["id"])
                suffix = " FOR UPDATE OF c,m,a" if DB_BACKEND == "postgresql" else ""
                mandate = con.execute(
                    """SELECT c.id AS contract_id,c.contract_number,c.client_id,c.servicing_status,
                       m.id AS mandate_id,m.source_account_id,m.maximum_amount_cents,m.status AS mandate_status,
                       m.expires_at,a.status AS account_status,a.currency AS account_currency
                       FROM advantage_contracts c JOIN advantage_collection_mandates m ON m.contract_id=c.id
                       JOIN accounts a ON a.id=m.source_account_id
                       WHERE c.id=? AND c.servicing_status='ACTIVE' AND m.status='ACTIVE'""" + suffix,
                    (contract_id,),
                ).fetchone()
                if not mandate:
                    skipped += 1
                    results.append({"contract_id": contract_id, "status": "SKIPPED", "reason": "MANDATE_OR_CONTRACT_CHANGED"})
                    continue
                installment_suffix = " FOR UPDATE" if DB_BACKEND == "postgresql" else ""
                installment = con.execute(
                    """SELECT * FROM advantage_installments WHERE contract_id=? AND due_at<=?
                       AND paid_cents<amount_cents ORDER BY due_at,installment_number LIMIT 1""" + installment_suffix,
                    (contract_id, today.isoformat()),
                ).fetchone()
                if not installment:
                    skipped += 1
                    results.append({"contract_id": contract_id, "status": "SKIPPED", "reason": "NO_DUE_UNPAID_INSTALLMENT"})
                    continue
                installment_id = int(installment["id"])
                last_attempt = con.execute(
                    "SELECT attempt_number,status,retry_after FROM advantage_collection_attempts WHERE installment_id=? ORDER BY attempt_number DESC LIMIT 1",
                    (installment_id,),
                ).fetchone()
                attempt_number = int(last_attempt["attempt_number"]) + 1 if last_attempt else 1
                if last_attempt and last_attempt["status"] == "FAILED":
                    if attempt_number > MAX_COLLECTION_ATTEMPTS:
                        skipped += 1
                        results.append({"contract_id": contract_id, "installment_id": installment_id,
                                        "status": "SKIPPED", "reason": "MAX_RETRIES_REACHED"})
                        continue
                    if last_attempt["retry_after"] and datetime.fromisoformat(last_attempt["retry_after"].replace("Z", "+00:00")) > now:
                        skipped += 1
                        results.append({"contract_id": contract_id, "installment_id": installment_id,
                                        "status": "SKIPPED", "reason": "RETRY_NOT_DUE",
                                        "retry_after": last_attempt["retry_after"]})
                        continue
                remaining = int(installment["amount_cents"]) - int(installment["paid_cents"])
                amount = remaining
                mandate_id = int(mandate["mandate_id"])
                account_id = int(mandate["source_account_id"])
                account = lock_account(con, account_id)
                failure_code = ""
                failure_message = ""
                if mandate["expires_at"] and datetime.fromisoformat(mandate["expires_at"].replace("Z", "+00:00")) <= now:
                    failure_code, failure_message = "MANDATE_EXPIRED", "Collection mandate has expired"
                elif not account or account["status"] != "ACTIVE" or account["currency"] != "DZD":
                    failure_code, failure_message = "ACCOUNT_UNAVAILABLE", "Linked account is not an active DZD account"
                elif amount > int(mandate["maximum_amount_cents"]):
                    failure_code, failure_message = "MANDATE_AMOUNT_LIMIT", "Due installment exceeds the customer's approved mandate limit"
                elif int(account["balance_cents"]) < amount:
                    failure_code, failure_message = "INSUFFICIENT_FUNDS", "Insufficient available balance"

                attempt_key = "ADV-COL-" + hashlib.sha256(
                    f"{contract_id}:{installment_id}:{mandate_id}:{attempt_number}".encode()
                ).hexdigest()[:40].upper()
                operation_id = transaction_id = None
                operation_reference = transaction_reference = journal_reference = None
                if not failure_code:
                    changed_balance = con.execute(
                        "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 WHERE id=? AND status='ACTIVE' AND currency='DZD' AND balance_cents>=?",
                        (amount, account_id, amount),
                    )
                    if changed_balance.rowcount != 1:
                        failure_code, failure_message = "BALANCE_CHANGED", "Available balance changed before collection could be posted"
                if failure_code:
                    retry_after = None
                    if attempt_number <= len(MANDATE_RETRY_DELAYS_DAYS):
                        retry_after = (now + timedelta(days=MANDATE_RETRY_DELAYS_DAYS[attempt_number - 1])).isoformat()
                    con.execute(
                        """INSERT INTO advantage_collection_attempts
                        (run_reference,contract_id,installment_id,mandate_id,attempt_number,amount_cents,
                         status,failure_code,failure_message,retry_after,idempotency_key,triggered_by_user_id)
                        VALUES(?,?,?,?,?,?,'FAILED',?,?,?,?,?)""",
                        (run_reference, contract_id, installment_id, mandate_id, attempt_number, amount,
                         failure_code, failure_message, retry_after, attempt_key, user["id"]),
                    )
                    failed += 1
                    attempted += 1
                    results.append({"contract_id": contract_id, "installment_id": installment_id,
                                    "attempt_number": attempt_number, "status": "FAILED", "failure_code": failure_code,
                                    "retry_after": retry_after, "amount_cents": amount})
                    notify_client_users(con, int(mandate["client_id"]), "ADVANTAGE", "Installment collection failed",
                                        f"Automated collection for {mandate['contract_number']} could not be completed ({failure_code}).",
                                        "ADVANTAGE_CONTRACT", contract_id)
                    continue

                servicing_hash = _fingerprint({"attempt_key": attempt_key, "amount_cents": amount})
                operation_id, operation_reference = _service_operation(
                    con, contract_id, amount, attempt_key, servicing_hash, user["id"], account_id,
                )
                transaction_reference = "TX-ADV-COL-" + uuid.uuid4().hex[:12].upper()
                tx = con.execute(
                    """INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,
                       description,idempotency_key,request_hash,created_by)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (transaction_reference, "ADVANTAGE_AUTOMATED_COLLECTION", account_id, amount, "COMPLETED",
                     f"Pre-authorized Advantage collection {mandate['contract_number']}", attempt_key,
                     servicing_hash, user["id"]),
                )
                transaction_id = int(tx.lastrowid)
                post_ledger(con, transaction_id, [
                    (account_id, "CUSTOMER_LIABILITY", "DEBIT", amount),
                    (None, "BANK_CLEARING", "CREDIT", amount),
                ])
                new_paid = int(installment["paid_cents"]) + amount
                changed_installment = con.execute(
                    "UPDATE advantage_installments SET paid_cents=?,status='PAID' WHERE id=? AND paid_cents=? AND paid_cents<amount_cents",
                    (new_paid, installment_id, installment["paid_cents"]),
                )
                if changed_installment.rowcount != 1:
                    raise HTTPException(409, "Installment changed concurrently; collection was rolled back")
                con.execute(
                    "INSERT INTO advantage_repayment_allocations(operation_id,installment_id,amount_cents) VALUES(?,?,?)",
                    (operation_id, installment_id, amount),
                )
                journal_reference = _service_journal(con, operation_id, contract_id, amount)
                outstanding = int(con.execute(
                    "SELECT COALESCE(SUM(amount_cents-paid_cents),0) AS amount FROM advantage_installments WHERE contract_id=?",
                    (contract_id,),
                ).fetchone()["amount"])
                if outstanding == 0:
                    con.execute("UPDATE advantage_contracts SET status='PAID',servicing_status='PAID' WHERE id=? AND servicing_status='ACTIVE'",
                                (contract_id,))
                    con.execute(
                        "INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('CONTRACT',?,?,?,?)",
                        (contract_id, user["id"], "PAID_IN_FULL", operation_reference),
                    )
                con.execute(
                    "INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('CONTRACT',?,?,?,?)",
                    (contract_id, user["id"], "AUTOMATED_COLLECTION_SUCCEEDED", f"{operation_reference};attempt={attempt_number}"),
                )
                result_snapshot = {
                    "id": operation_id, "reference": operation_reference,
                    "transaction_reference": transaction_reference, "journal_reference": journal_reference,
                    "operation_type": "REPAYMENT", "amount_cents": amount,
                    "outstanding_cents": outstanding, "servicing_status": "PAID" if outstanding == 0 else "ACTIVE",
                    "allocations": [{"installment_number": int(installment["installment_number"]), "amount_cents": amount}],
                    "replayed": False,
                }
                con.execute("INSERT INTO advantage_servicing_results(operation_id,result_payload) VALUES(?,?)",
                            (operation_id, json.dumps(result_snapshot, sort_keys=True, separators=(",", ":"))))
                con.execute(
                    """INSERT INTO advantage_collection_attempts
                    (run_reference,contract_id,installment_id,mandate_id,attempt_number,amount_cents,status,
                     idempotency_key,servicing_operation_id,transaction_id,triggered_by_user_id)
                    VALUES(?,?,?,?,?,?,'SUCCEEDED',?,?,?,?)""",
                    (run_reference, contract_id, installment_id, mandate_id, attempt_number, amount,
                     attempt_key, operation_id, transaction_id, user["id"]),
                )
                audit(con, user["id"], "ADVANTAGE_AUTOMATED_COLLECTION_POSTED", "ADVANTAGE_CONTRACT", contract_id,
                      f"operation={operation_reference};transaction={transaction_reference};attempt={attempt_number}")
                notify_client_users(con, int(mandate["client_id"]), "ADVANTAGE", "Installment collected",
                                    f"An installment payment of {amount / 100:.2f} DZD was collected for {mandate['contract_number']}.",
                                    "ADVANTAGE_CONTRACT", contract_id)
                succeeded += 1
                attempted += 1
                results.append({"contract_id": contract_id, "installment_id": installment_id,
                                "attempt_number": attempt_number, "status": "SUCCEEDED", "amount_cents": amount,
                                "operation_reference": operation_reference, "transaction_reference": transaction_reference,
                                "outstanding_cents": outstanding})

            result = {
                "run_reference": run_reference, "run_date": today.isoformat(),
                "considered_count": considered, "attempted_count": attempted,
                "success_count": succeeded, "failure_count": failed, "skipped_count": skipped,
                "items": results, "replayed": False,
                "internal_ledger_only": True,
                "note": "Collections debit the customer's SEREVA account under a recorded mandate. No external bank/payment rail is called.",
            }
            run_cur = con.execute(
                """INSERT INTO advantage_collection_runs
                (run_reference,run_date,idempotency_key,request_hash,actor_user_id,considered_count,
                 attempted_count,success_count,failure_count,skipped_count,result_payload)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (run_reference, today.isoformat(), body.idempotency_key, request_hash, user["id"], considered,
                 attempted, succeeded, failed, skipped, json.dumps(result, sort_keys=True, separators=(",", ":"))),
            )
            audit(con, user["id"], "ADVANTAGE_COLLECTION_RUN_COMPLETED", "ADVANTAGE_COLLECTION_RUN", int(run_cur.lastrowid),
                  f"reference={run_reference};attempted={attempted};success={succeeded};failed={failed};skipped={skipped}")
        return result

    @router.post("/api/internal/workers/advantage-collections/{job_id}/execute", include_in_schema=False)
    def execute_scheduled_collection_job(
        job_id: int,
        x_collection_worker_token: str = Header(default="", alias="X-Collection-Worker-Token"),
        x_collection_lease_token: str = Header(default="", alias="X-Collection-Lease-Token"),
    ):
        expected_token = os.getenv("BANKSERVICES_COLLECTION_WORKER_TOKEN", "").strip()
        if len(expected_token) < 32 or not hmac.compare_digest(expected_token, x_collection_worker_token):
            raise HTTPException(401, "Worker authentication failed")
        with managed_connection() as con:
            job = con.execute("SELECT * FROM advantage_collection_worker_jobs WHERE id=?", (job_id,)).fetchone()
            if not job:
                raise HTTPException(404, "Scheduled collection job not found")
            if job["status"] == "SUCCEEDED" and job["result_payload"]:
                result = json.loads(job["result_payload"])
                result["replayed_job"] = True
                return result
            if job["status"] != "RUNNING" or not hmac.compare_digest(str(job["lease_token"]), x_collection_lease_token):
                raise HTTPException(409, "Job lease is missing, expired, or no longer owned by this worker")
            lease_expiry = datetime.fromisoformat(str(job["lease_expires_at"]).replace("Z", "+00:00"))
            if lease_expiry <= datetime.now(timezone.utc):
                raise HTTPException(409, "Worker lease expired; claim the job again before execution")
            actor = con.execute(
                "SELECT id,username,role,client_id,branch_id FROM users WHERE id=? AND role='ADMIN' AND active=1",
                (job["actor_user_id"],),
            ).fetchone()
            if not actor:
                raise HTTPException(409, "Scheduled administrator is no longer active")
            job_key = str(job["idempotency_key"])
            attempts = int(job["attempts"])
            prior_run = con.execute(
                "SELECT actor_user_id,result_payload FROM advantage_collection_runs WHERE idempotency_key=?",
                (job_key,),
            ).fetchone()
        try:
            if prior_run:
                if int(prior_run["actor_user_id"]) != int(actor["id"]):
                    raise HTTPException(409, "Scheduled run key belongs to a different administrator")
                result = json.loads(prior_run["result_payload"])
                result["replayed"] = True
            else:
                result = run_collections(CollectionRunIn(idempotency_key=job_key), user=dict(actor))
        except Exception as exc:
            retryable = attempts < 5
            delay_seconds = min(3600, 60 * (2 ** max(0, attempts - 1)))
            retry_at = (datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)).isoformat() if retryable else None
            with transaction() as con:
                con.execute(
                    "UPDATE advantage_collection_worker_jobs SET status=?,lease_token='',lease_expires_at=NULL,"
                    "next_attempt_at=?,last_error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='RUNNING' AND lease_token=?",
                    ("RETRY" if retryable else "FAILED", retry_at, f"{type(exc).__name__}: scheduled collection execution failed"[:240], job_id, x_collection_lease_token),
                )
            raise HTTPException(503, "Scheduled collection execution failed; retry policy has been applied") from exc
        with transaction() as con:
            changed = con.execute(
                "UPDATE advantage_collection_worker_jobs SET status='SUCCEEDED',lease_token='',lease_expires_at=NULL,"
                "result_payload=?,last_error='',updated_at=CURRENT_TIMESTAMP,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='RUNNING' AND lease_token=?",
                (json.dumps(result, sort_keys=True, separators=(",", ":")), job_id, x_collection_lease_token),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "Worker lease changed after collection run; replay the same job key to recover")
        return {**result, "scheduled_job_id": job_id}

    @router.get("/api/admin/advantage/collections/jobs")
    def list_collection_jobs(limit: int = Query(50, ge=1, le=200), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                "SELECT id,job_type,run_date,status,idempotency_key,actor_user_id,attempts,next_attempt_at,"
                "last_error,created_at,updated_at,started_at,completed_at FROM advantage_collection_worker_jobs "
                "ORDER BY id DESC LIMIT ?", (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/admin/advantage/collections/runs")
    def list_collection_runs(limit: int = Query(50, ge=1, le=200), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                """SELECT id,run_reference,run_date,considered_count,attempted_count,success_count,
                   failure_count,skipped_count,created_at FROM advantage_collection_runs ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/admin/advantage/collections/attempts")
    def list_collection_attempts(limit: int = Query(100, ge=1, le=500), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                """SELECT a.*,c.contract_number,i.installment_number,m.source_account_id
                   FROM advantage_collection_attempts a JOIN advantage_contracts c ON c.id=a.contract_id
                   JOIN advantage_installments i ON i.id=a.installment_id
                   JOIN advantage_collection_mandates m ON m.id=a.mandate_id
                   ORDER BY a.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/admin/advantage/collections/overview")
    def collection_overview(user=Depends(require_roles("ADMIN"))):
        today = datetime.now(timezone.utc).date().isoformat()
        with managed_connection() as con:
            due = con.execute(
                """SELECT COUNT(DISTINCT c.id) AS contracts_due,COALESCE(SUM(i.amount_cents-i.paid_cents),0) AS due_cents
                   FROM advantage_contracts c JOIN advantage_installments i ON i.contract_id=c.id
                   JOIN advantage_collection_mandates m ON m.contract_id=c.id AND m.status='ACTIVE'
                   WHERE c.servicing_status='ACTIVE' AND i.due_at<=? AND i.paid_cents<i.amount_cents""",
                (today,),
            ).fetchone()
            active_mandates = con.execute("SELECT COUNT(*) AS count FROM advantage_collection_mandates WHERE status='ACTIVE'").fetchone()
            failures = con.execute("SELECT COUNT(*) AS count FROM advantage_collection_attempts WHERE status='FAILED'").fetchone()
            latest = con.execute("SELECT run_reference,run_date,success_count,failure_count,skipped_count FROM advantage_collection_runs ORDER BY id DESC LIMIT 1").fetchone()
        return {"contracts_due": int(due["contracts_due"]), "due_cents": int(due["due_cents"]),
                "active_mandates": int(active_mandates["count"]), "failed_attempts": int(failures["count"]),
                "latest_run": _row_dict(latest), "external_payment_rail_connected": False}

    @router.post("/api/admin/advantage/repayments/{operation_id}/reverse", status_code=201)
    def reverse_repayment(operation_id: int, body: ReversalIn, user=Depends(require_roles("ADMIN"))):
        request_hash = _fingerprint({"operation_id": operation_id, "reason": body.reason.strip()})
        with transaction() as con:
            lock_idempotency_key(con, body.idempotency_key)
            previous = con.execute(
                "SELECT id,actor_user_id,request_hash,result_payload FROM advantage_repayment_reversals WHERE idempotency_key=?",
                (body.idempotency_key,),
            ).fetchone()
            if previous:
                if int(previous["actor_user_id"]) != int(user["id"]) or previous["request_hash"] != request_hash:
                    raise HTTPException(409, "Reversal idempotency key belongs to another request")
                result = json.loads(previous["result_payload"])
                result["id"] = int(previous["id"])
                result["replayed"] = True
                return result
            if _idempotency_collision(con, body.idempotency_key):
                raise HTTPException(409, "Idempotency key is already reserved by another banking operation")
            suffix = " FOR UPDATE OF o,c" if DB_BACKEND == "postgresql" else ""
            original = con.execute(
                """SELECT o.*,c.client_id,c.contract_number,c.servicing_status,c.status AS contract_status
                   FROM advantage_servicing_operations o JOIN advantage_contracts c ON c.id=o.contract_id
                   WHERE o.id=?""" + suffix,
                (operation_id,),
            ).fetchone()
            if not original:
                raise HTTPException(404, "Repayment operation not found")
            if original["operation_type"] not in ("REPAYMENT", "EARLY_SETTLEMENT") or not original["source_account_id"]:
                raise HTTPException(409, "Only completed account-funded repayment operations can be reversed")
            if con.execute("SELECT 1 FROM advantage_repayment_reversals WHERE original_operation_id=?", (operation_id,)).fetchone():
                raise HTTPException(409, "This repayment operation has already been reversed")
            source_account_id = int(original["source_account_id"])
            account = lock_account(con, source_account_id)
            if not account or account["status"] == "CLOSED" or account["currency"] != "DZD":
                raise HTTPException(409, "The original DZD account cannot accept a reversal credit; manual recovery is required")
            allocations = con.execute(
                "SELECT installment_id,amount_cents FROM advantage_repayment_allocations WHERE operation_id=? ORDER BY installment_id" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""),
                (operation_id,),
            ).fetchall()
            amount = int(original["amount_cents"])
            if not allocations or sum(int(row["amount_cents"]) for row in allocations) != amount:
                raise HTTPException(409, "Original repayment allocation does not reconcile; manual review is required")
            installment_ids = [int(row["installment_id"]) for row in allocations]
            placeholders = ",".join("?" for _ in installment_ids)
            install_rows = con.execute(
                f"SELECT id,paid_cents,amount_cents,due_at FROM advantage_installments WHERE id IN ({placeholders}) ORDER BY id" + (" FOR UPDATE" if DB_BACKEND == "postgresql" else ""),
                installment_ids,
            ).fetchall()
            paid_by_id = {int(row["id"]): int(row["paid_cents"]) for row in install_rows}
            for allocation in allocations:
                iid = int(allocation["installment_id"])
                if paid_by_id.get(iid, 0) < int(allocation["amount_cents"]):
                    raise HTTPException(409, "Repayment cannot be reversed because installment allocations no longer reconcile")
            consume_step_up_totp(con, user["id"], body.totp_code)

            reversal_reference = "ADV-REV-" + uuid.uuid4().hex[:14].upper()
            tx_reference = "TX-ADV-REV-" + uuid.uuid4().hex[:12].upper()
            journal_reference = "ADV-RJ-" + uuid.uuid4().hex[:14].upper()
            transaction_key = "ADV-REV-TX-" + hashlib.sha256(body.idempotency_key.encode()).hexdigest()[:32].upper()
            tx = con.execute(
                """INSERT INTO transactions(reference,transaction_type,destination_account_id,amount_cents,status,
                   description,idempotency_key,request_hash,created_by)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (tx_reference, "ADVANTAGE_REPAYMENT_REVERSAL", source_account_id, amount, "COMPLETED",
                 f"Reversal of Advantage repayment {original['reference']}", transaction_key, request_hash, user["id"]),
            )
            transaction_id = int(tx.lastrowid)
            post_ledger(con, transaction_id, [
                (None, "BANK_CLEARING", "DEBIT", amount),
                (source_account_id, "CUSTOMER_LIABILITY", "CREDIT", amount),
            ])
            credited = con.execute(
                "UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 WHERE id=? AND status<>'CLOSED'",
                (amount, source_account_id),
            )
            if credited.rowcount != 1:
                raise HTTPException(409, "Account state changed; reversal was rolled back")
            today = datetime.now(timezone.utc).date().isoformat()
            new_allocations = []
            for allocation in allocations:
                iid = int(allocation["installment_id"])
                take = int(allocation["amount_cents"])
                old_paid = paid_by_id[iid]
                new_paid = old_paid - take
                installment = next(row for row in install_rows if int(row["id"]) == iid)
                if new_paid == int(installment["amount_cents"]):
                    status = "PAID"
                elif installment["due_at"] < today:
                    status = "OVERDUE"
                elif new_paid > 0:
                    status = "PARTIAL"
                else:
                    status = "DUE"
                changed = con.execute(
                    "UPDATE advantage_installments SET paid_cents=?,status=? WHERE id=? AND paid_cents=?",
                    (new_paid, status, iid, old_paid),
                )
                if changed.rowcount != 1:
                    raise HTTPException(409, "Installment changed during reversal; all reversal postings were rolled back")
                new_allocations.append((iid, take))
            outstanding = int(con.execute(
                "SELECT COALESCE(SUM(amount_cents-paid_cents),0) AS amount FROM advantage_installments WHERE contract_id=?",
                (original["contract_id"],),
            ).fetchone()["amount"])
            if outstanding > 0 and original["contract_status"] == "PAID":
                con.execute("UPDATE advantage_contracts SET status='ACTIVE',servicing_status='ACTIVE' WHERE id=? AND servicing_status='PAID'",
                            (original["contract_id"],))

            result = {
                "reference": reversal_reference, "original_operation_id": operation_id,
                "original_reference": original["reference"], "transaction_reference": tx_reference,
                "journal_reference": journal_reference, "amount_cents": amount,
                "outstanding_cents": outstanding, "servicing_status": "ACTIVE" if outstanding else "PAID",
                "reason": body.reason.strip(), "replayed": False,
            }
            reversal = con.execute(
                """INSERT INTO advantage_repayment_reversals
                (original_operation_id,contract_id,amount_cents,reason,reference,idempotency_key,request_hash,
                 transaction_id,actor_user_id,result_payload)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (operation_id, original["contract_id"], amount, body.reason.strip(), reversal_reference,
                 body.idempotency_key, request_hash, transaction_id, user["id"],
                 json.dumps(result, sort_keys=True, separators=(",", ":"))),
            )
            reversal_id = int(reversal.lastrowid)
            con.executemany(
                "INSERT INTO advantage_repayment_reversal_allocations(reversal_id,installment_id,amount_cents) VALUES(?,?,?)",
                [(reversal_id, iid, take) for iid, take in new_allocations],
            )
            journal = con.execute(
                "INSERT INTO advantage_repayment_reversal_journals(reversal_id,contract_id,reference,currency) VALUES(?,?,?,'DZD')",
                (reversal_id, original["contract_id"], journal_reference),
            )
            con.executemany(
                "INSERT INTO advantage_repayment_reversal_entries(journal_id,account_code,side,amount_cents) VALUES(?,?,?,?)",
                [(journal.lastrowid, "FINANCING_RECEIVABLE", "DEBIT", amount),
                 (journal.lastrowid, "CUSTOMER_DEPOSIT_LIABILITY", "CREDIT", amount)],
            )
            con.execute(
                "INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('CONTRACT',?,?,?,?)",
                (original["contract_id"], user["id"], "REPAYMENT_REVERSED", f"{reversal_reference};original={original['reference']}"),
            )
            audit(con, user["id"], "ADVANTAGE_REPAYMENT_REVERSED", "ADVANTAGE_CONTRACT", original["contract_id"],
                  f"reversal={reversal_reference};original={original['reference']};transaction={tx_reference}")
            notify_client_users(con, int(original["client_id"]), "ADVANTAGE", "Repayment reversed",
                                f"A repayment of {amount / 100:.2f} DZD was reversed and returned to the original account.",
                                "ADVANTAGE_CONTRACT", int(original["contract_id"]))
        return {**result, "id": reversal_id}

    @router.get("/api/admin/advantage/repayments/operations")
    def list_repayment_operations(limit: int = Query(100, ge=1, le=300), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                """SELECT o.id,o.contract_id,o.operation_type,o.amount_cents,o.reference,o.created_at,
                   o.source_account_id,c.contract_number,cl.customer_number,cl.first_name,cl.last_name,
                   a.account_number,r.reference AS reversal_reference
                   FROM advantage_servicing_operations o JOIN advantage_contracts c ON c.id=o.contract_id
                   JOIN clients cl ON cl.id=c.client_id LEFT JOIN accounts a ON a.id=o.source_account_id
                   LEFT JOIN advantage_repayment_reversals r ON r.original_operation_id=o.id
                   WHERE o.operation_type IN ('REPAYMENT','EARLY_SETTLEMENT') ORDER BY o.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/admin/advantage/repayments/reversals")
    def list_reversals(limit: int = Query(100, ge=1, le=300), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            rows = con.execute(
                """SELECT r.id,r.reference,r.original_operation_id,o.reference AS original_reference,
                   r.contract_id,c.contract_number,r.amount_cents,r.reason,r.transaction_id,
                   r.actor_user_id,r.created_at FROM advantage_repayment_reversals r
                   JOIN advantage_servicing_operations o ON o.id=r.original_operation_id
                   JOIN advantage_contracts c ON c.id=r.contract_id ORDER BY r.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    return router
