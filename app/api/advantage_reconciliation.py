"""Admin-only import and exact-match reconciliation of external Advantage evidence."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, field_validator, model_validator

from app.database import managed_connection, transaction
from app.schemas.requests import StrictRequestModel
from app.repositories.transactions import lock_idempotency_key


class StatementLineIn(StrictRequestModel):
    line_number: int = Field(ge=1, le=1000000)
    line_reference: str = Field(min_length=1, max_length=120)
    external_reference: str = Field(min_length=4, max_length=120)
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    currency: str = Field(default="DZD", pattern=r"^DZD$")
    posted_at: str = Field(min_length=10, max_length=40)
    description: str = Field(default="", max_length=500)

    @field_validator("line_reference", "external_reference")
    @classmethod
    def normalize_reference(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Reference cannot be blank")
        return value

    @field_validator("posted_at")
    @classmethod
    def valid_posted_at(cls, value: str) -> str:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("posted_at must be an ISO-8601 timestamp") from exc
        return value


class StatementBatchIn(StrictRequestModel):
    source_name: str = Field(min_length=2, max_length=120)
    statement_date: str = Field(min_length=10, max_length=10)
    idempotency_key: str = Field(min_length=8, max_length=128)
    lines: list[StatementLineIn] = Field(min_length=1, max_length=1000)

    @field_validator("source_name", "idempotency_key")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value

    @field_validator("statement_date")
    @classmethod
    def valid_statement_date(cls, value: str) -> str:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("statement_date must be YYYY-MM-DD") from exc
        return value

    @model_validator(mode="after")
    def unique_lines(self):
        nums = [line.line_number for line in self.lines]
        refs = [line.line_reference for line in self.lines]
        if len(nums) != len(set(nums)) or len(refs) != len(set(refs)):
            raise ValueError("Statement line numbers and line references must be unique")
        return self


def _fingerprint(body: StatementBatchIn) -> str:
    canonical = body.model_dump(exclude={"idempotency_key"})
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_advantage_reconciliation_router(require_roles, audit) -> APIRouter:
    router = APIRouter(tags=["Advantage statement reconciliation"])

    @router.post("/api/admin/advantage/reconciliation/batches", status_code=201)
    def import_statement(body: StatementBatchIn, user=Depends(require_roles("ADMIN"))):
        fingerprint = _fingerprint(body)
        with transaction() as con:
            lock_idempotency_key(con, "advantage-statement:" + body.idempotency_key)
            prior = con.execute(
                "SELECT b.id,b.request_hash,b.actor_user_id,r.result_payload FROM advantage_statement_batches b "
                "JOIN advantage_statement_batch_results r ON r.batch_id=b.id WHERE b.idempotency_key=?",
                (body.idempotency_key,),
            ).fetchone()
            if prior:
                if prior["request_hash"] != fingerprint or int(prior["actor_user_id"]) != int(user["id"]):
                    raise HTTPException(409, "Idempotency key was already used for a different statement import")
                return json.loads(prior["result_payload"])

            batch_reference = f"STMT-{uuid.uuid4().hex[:20].upper()}"
            seen_refs: set[str] = set()
            matched = exceptions = 0
            line_results = []
            prepared_lines = []
            for line in sorted(body.lines, key=lambda item: item.line_number):
                operation = None
                status = "UNMATCHED"
                if line.external_reference in seen_refs:
                    status = "DUPLICATE_REFERENCE"
                else:
                    seen_refs.add(line.external_reference)
                    operation = con.execute(
                        "SELECT id,amount_cents,operation_type FROM advantage_servicing_operations "
                        "WHERE external_reference=? AND operation_type IN ('DOWN_PAYMENT_CONFIRMATION','DISBURSEMENT')",
                        (line.external_reference,),
                    ).fetchone()
                    if operation:
                        if int(operation["amount_cents"]) != line.amount_cents:
                            status = "AMOUNT_MISMATCH"
                        else:
                            used = con.execute(
                                "SELECT 1 FROM advantage_statement_lines WHERE servicing_operation_id=? LIMIT 1",
                                (operation["id"],),
                            ).fetchone()
                            status = "ALREADY_RECONCILED" if used else "MATCHED"
                operation_id = int(operation["id"]) if operation and status == "MATCHED" else None
                if status == "MATCHED":
                    matched += 1
                else:
                    exceptions += 1
                prepared_lines.append((line, status, operation_id, operation["operation_type"] if operation_id else None))
            cur = con.execute(
                "INSERT INTO advantage_statement_batches(batch_reference,source_name,statement_date,idempotency_key,request_hash,actor_user_id,line_count,matched_count,exception_count) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (batch_reference, body.source_name.strip(), body.statement_date, body.idempotency_key,
                 fingerprint, user["id"], len(body.lines), matched, exceptions),
            )
            batch_id = cur.lastrowid
            for line, status, operation_id, operation_type in prepared_lines:
                con.execute(
                    "INSERT INTO advantage_statement_lines(batch_id,line_number,line_reference,external_reference,amount_cents,currency,posted_at,description,match_status,servicing_operation_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (batch_id, line.line_number, line.line_reference.strip(), line.external_reference.strip(),
                     line.amount_cents, line.currency, line.posted_at, line.description.strip(), status, operation_id),
                )
                line_results.append({
                    "line_number": line.line_number,
                    "line_reference": line.line_reference,
                    "external_reference": line.external_reference,
                    "amount_cents": line.amount_cents,
                    "status": status,
                    "servicing_operation_id": operation_id,
                    "operation_type": operation_type,
                })
            result = {
                "batch_id": batch_id,
                "batch_reference": batch_reference,
                "statement_date": body.statement_date,
                "source_name": body.source_name,
                "line_count": len(body.lines),
                "matched_count": matched,
                "exception_count": exceptions,
                "lines": line_results,
                "evidence_only": True,
                "financial_postings_created": False,
                "note": "Matches link statement evidence to recorded operations; they do not initiate transfers or alter contract/account balances.",
            }
            con.execute(
                "INSERT INTO advantage_statement_batch_results(batch_id,result_payload) VALUES(?,?)",
                (batch_id, json.dumps(result, sort_keys=True, separators=(",", ":"))),
            )
            audit(con, user["id"], "ADVANTAGE_STATEMENT_BATCH_IMPORTED", "ADVANTAGE_STATEMENT_BATCH", batch_id,
                  f"{len(body.lines)} lines; {matched} matched; {exceptions} exceptions; source={body.source_name[:80]}")
            return result

    @router.get("/api/admin/advantage/reconciliation/batches")
    def list_batches(limit: int = 50, user=Depends(require_roles("ADMIN"))):
        limit = max(1, min(int(limit), 200))
        with managed_connection() as con:
            rows = con.execute(
                "SELECT id,batch_reference,source_name,statement_date,line_count,matched_count,exception_count,created_at "
                "FROM advantage_statement_batches ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/admin/advantage/reconciliation/batches/{batch_id}")
    def get_batch(batch_id: int, user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            row = con.execute(
                "SELECT b.id,b.batch_reference,b.source_name,b.statement_date,b.line_count,b.matched_count,b.exception_count,b.created_at,r.result_payload "
                "FROM advantage_statement_batches b JOIN advantage_statement_batch_results r ON r.batch_id=b.id WHERE b.id=?",
                (batch_id,),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Statement batch not found")
        result = json.loads(row["result_payload"])
        result["created_at"] = row["created_at"]
        return result

    return router
