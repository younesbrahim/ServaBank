"""Safe log-field normalization and privacy-preserving identifiers."""
from __future__ import annotations

import hashlib
import hmac


def safe_log_text(value: object, max_length: int = 250) -> str:
    """Strip control characters and cap untrusted values before logging."""
    if max_length < 1:
        return ""
    text = str(value or "")
    cleaned = "".join(ch for ch in text if ch.isprintable() and ch not in "\r\n\x7f")
    return cleaned[:max_length]


def subject_fingerprint(value: object, key: bytes) -> str:
    """Return a keyed, non-reversible correlation identifier for a login name."""
    normalized = safe_log_text(value, 120).strip().casefold()
    digest = hmac.new(key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
    return "h1_" + digest[:20]
