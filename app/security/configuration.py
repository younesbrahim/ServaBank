"""Fail-closed validation for cryptographic application configuration."""
from __future__ import annotations

import re


_PLACEHOLDER_MARKERS = (
    "change_this",
    "replace_me",
    "replace-this",
    "your_secret",
    "your-secret",
    "generate_me",
    "example_secret",
    "demo_secret",
)


def load_signing_secret(value: str | None) -> bytes:
    """Validate the signing/encryption root secret for every database backend.

    The key is used for bearer-token signing and key derivation for encrypted
    customer data. A fixed demo fallback is never safe, including local mode.
    """
    if value is None or not value.strip():
        raise RuntimeError(
            "BANKSERVICES_SECRET is required. Generate a unique random secret of at least 32 bytes."
        )
    normalized = value.strip()
    lowered = normalized.casefold()
    if len(normalized.encode("utf-8")) < 32:
        raise RuntimeError("BANKSERVICES_SECRET must contain at least 32 UTF-8 bytes.")
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        raise RuntimeError("BANKSERVICES_SECRET contains a known placeholder value; configure a unique secret.")
    if len(set(normalized)) < 8 or re.fullmatch(r"(.)\1+", normalized):
        raise RuntimeError("BANKSERVICES_SECRET has insufficient character diversity; generate a random secret.")
    return normalized.encode("utf-8")
