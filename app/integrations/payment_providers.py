"""Fail-closed payment-provider webhook verification primitives.

No outbound collection/disbursement method is implemented here. A provider-specific
adapter must be independently integrated and tested before external money movement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass


class InvalidProviderWebhook(ValueError):
    pass


@dataclass(frozen=True)
class ProviderEvent:
    event_id: str
    event_type: str


class GenericHmacWebhookVerifier:
    """Generic SHA-256 HMAC verifier for the explicitly configured webhook adapter."""
    code = "hmac-generic"
    signature_header_prefix = "sha256="

    def verify(self, payload: bytes, signature: str, secret: str) -> bool:
        if not secret or len(secret) < 32 or not signature.startswith(self.signature_header_prefix):
            return False
        supplied = signature[len(self.signature_header_prefix):].strip().lower()
        if not re.fullmatch(r"[a-f0-9]{64}", supplied):
            return False
        expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, supplied)

    def parse_event(self, payload: bytes) -> ProviderEvent:
        try:
            body = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidProviderWebhook("Webhook body must be valid UTF-8 JSON") from exc
        if not isinstance(body, dict):
            raise InvalidProviderWebhook("Webhook body must be a JSON object")
        event_id = str(body.get("event_id", "")).strip()
        event_type = str(body.get("event_type", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{6,128}", event_id):
            raise InvalidProviderWebhook("Provider event_id is missing or invalid")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{3,100}", event_type):
            raise InvalidProviderWebhook("Provider event_type is missing or invalid")
        return ProviderEvent(event_id=event_id, event_type=event_type)


hmac_webhook_verifier = GenericHmacWebhookVerifier()
