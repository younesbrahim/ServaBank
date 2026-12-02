"""Signed webhook intake. Events are evidence-only and never move money by themselves."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Query

from app.database import managed_connection, transaction
from app.integrations.payment_providers import InvalidProviderWebhook, hmac_webhook_verifier


def build_payment_provider_webhook_router(require_roles):
    router = APIRouter(tags=["Payment provider webhook intake"])

    @router.post("/api/webhooks/payment-providers/hmac-generic", status_code=202)
    async def receive_provider_webhook(
        request: Request,
        x_provider_signature: str = Header(default="", alias="X-Provider-Signature"),
    ):
        secret = os.getenv("BANK_PAYMENT_WEBHOOK_SECRET", "").strip()
        if len(secret) < 32:
            raise HTTPException(503, "Payment provider webhook intake is not configured")
        payload = await request.body()
        if len(payload) > 256 * 1024:
            raise HTTPException(413, "Webhook payload exceeds 256 KiB")
        if not hmac_webhook_verifier.verify(payload, x_provider_signature, secret):
            raise HTTPException(401, "Invalid provider webhook signature")
        try:
            event = hmac_webhook_verifier.parse_event(payload)
        except InvalidProviderWebhook as exc:
            raise HTTPException(400, str(exc)) from exc
        payload_hash = hashlib.sha256(payload).hexdigest()
        with transaction() as con:
            inserted = con.execute(
                "INSERT INTO advantage_payment_provider_events(provider_code,provider_event_id,event_type,payload_hash) "
                "VALUES(?,?,?,?) ON CONFLICT(provider_code,provider_event_id) DO NOTHING",
                (hmac_webhook_verifier.code, event.event_id, event.event_type, payload_hash),
            ).rowcount == 1
            stored = con.execute(
                "SELECT id,event_type,payload_hash,processing_status FROM advantage_payment_provider_events "
                "WHERE provider_code=? AND provider_event_id=?",
                (hmac_webhook_verifier.code, event.event_id),
            ).fetchone()
            if not stored or stored["payload_hash"] != payload_hash or stored["event_type"] != event.event_type:
                raise HTTPException(409, "Provider event identifier was already used with different content")
        return {"accepted": True, "event_id": event.event_id, "status": stored["processing_status"],
                "replayed": not inserted}

    @router.get("/api/admin/payment-provider-events")
    def list_provider_events(
        limit: int = Query(100, ge=1, le=500),
        user=Depends(require_roles("ADMIN")),
    ):
        with managed_connection() as con:
            rows = con.execute(
                "SELECT id,provider_code,provider_event_id,event_type,payload_hash,signature_algorithm,"
                "processing_status,received_at,processed_at FROM advantage_payment_provider_events "
                "ORDER BY id DESC LIMIT ?", (limit,),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "money_movement_enabled": False}

    return router

