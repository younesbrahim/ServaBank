"""Versioned password hashing with transparent upgrades from legacy hashes.

New hashes use PBKDF2-HMAC-SHA256 with a per-password random 16-byte salt.
The legacy base64(salt || digest) format remains readable for seamless upgrades.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
CURRENT_ITERATIONS = 600_000
LEGACY_ITERATIONS = 180_000
_MIN_ACCEPTED_ITERATIONS = 10_000
_MAX_ACCEPTED_ITERATIONS = 2_000_000
_SALT_BYTES = 16
_DKLEN = 32


def hash_password(
    password: str,
    salt: bytes | None = None,
    *,
    iterations: int = CURRENT_ITERATIONS,
) -> str:
    """Create a self-describing password hash suitable for long-term storage."""
    if not isinstance(password, str):
        raise TypeError("password must be a string")
    if not (_MIN_ACCEPTED_ITERATIONS <= iterations <= _MAX_ACCEPTED_ITERATIONS):
        raise ValueError("PBKDF2 iteration count is outside the accepted bounds")
    if salt is None:
        salt = secrets.token_bytes(_SALT_BYTES)
    if not isinstance(salt, bytes) or len(salt) < _SALT_BYTES:
        raise ValueError("password salt must contain at least 16 bytes")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=_DKLEN)
    return "$".join((ALGORITHM, str(iterations), base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")))


def _decode_b64(value: str) -> bytes:
    return base64.b64decode(value.encode("ascii"), validate=True)


def _verify_versioned(password: str, encoded: str) -> tuple[bool, int | None]:
    try:
        algorithm, raw_iterations, raw_salt, raw_digest = encoded.split("$", 3)
        if algorithm != ALGORITHM:
            return False, None
        iterations = int(raw_iterations)
        if not (_MIN_ACCEPTED_ITERATIONS <= iterations <= _MAX_ACCEPTED_ITERATIONS):
            return False, None
        salt = _decode_b64(raw_salt)
        expected = _decode_b64(raw_digest)
        if len(salt) < _SALT_BYTES or len(expected) != _DKLEN:
            return False, None
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=_DKLEN)
        return hmac.compare_digest(actual, expected), iterations
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        return False, None


def _verify_legacy(password: str, encoded: str) -> bool:
    """Verify the previous base64(salt || PBKDF2 digest) representation."""
    try:
        raw = _decode_b64(encoded)
        if len(raw) != _SALT_BYTES + _DKLEN:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw[:_SALT_BYTES], LEGACY_ITERATIONS, dklen=_DKLEN)
        return hmac.compare_digest(actual, raw[_SALT_BYTES:])
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        return False


def verify_password(password: str, encoded: str) -> bool:
    """Verify both current and legacy encodings; malformed values fail closed."""
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    if encoded.startswith(ALGORITHM + "$"):
        return _verify_versioned(password, encoded)[0]
    return _verify_legacy(password, encoded)


def needs_rehash(encoded: str) -> bool:
    """Return True for legacy hashes or current hashes below the configured cost."""
    if not isinstance(encoded, str) or not encoded.startswith(ALGORITHM + "$"):
        return True
    try:
        algorithm, raw_iterations, *_ = encoded.split("$", 3)
        iterations = int(raw_iterations)
        return (
            algorithm != ALGORITHM
            or not (_MIN_ACCEPTED_ITERATIONS <= iterations <= _MAX_ACCEPTED_ITERATIONS)
            or iterations < CURRENT_ITERATIONS
        )
    except (TypeError, ValueError):
        return True

# A fixed dummy verifier lets login perform the same expensive KDF for unknown
# and disabled users without creating an account or retaining a plaintext secret.
DUMMY_PASSWORD_HASH = "pbkdf2_sha256$600000$QmFua1NlcnZpY2VzRHVtbXlTYWx0$gPDPInO1WEr2ghDyjfAe/LW9N57hp11EA5/PE57Q8/A="
