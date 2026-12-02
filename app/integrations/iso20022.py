"""Provider-neutral ISO 20022 payment adapter contracts.

The application can create and validate payment instructions locally. A real
provider adapter must be supplied by a licensed banking/payment partner and
must implement authentication, signing, submission, status inquiry and
reconciliation outside this simulator.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

@dataclass(frozen=True)
class ProviderSubmission:
    accepted: bool
    provider_reference: str | None = None
    status: str = "NOT_CONFIGURED"
    message: str = "No licensed payment provider is configured."

@runtime_checkable
class ISO20022PaymentProvider(Protocol):
    """Contract implemented by a licensed provider connector."""
    def submit_payment(self, *, message_id: str, message_type: str, payload_xml: str) -> ProviderSubmission: ...
    def get_payment_status(self, *, provider_reference: str) -> ProviderSubmission: ...

class UnconfiguredProvider:
    """Fail-closed placeholder: it never sends or simulates an external payment."""
    def submit_payment(self, *, message_id: str, message_type: str, payload_xml: str) -> ProviderSubmission:
        return ProviderSubmission(accepted=False, status="NOT_CONFIGURED", message="Configure a licensed provider adapter before submitting payments.")
    def get_payment_status(self, *, provider_reference: str) -> ProviderSubmission:
        return ProviderSubmission(accepted=False, status="NOT_CONFIGURED", message="No provider status endpoint is configured.")
