"""Fail-closed security invariants for public/cloud deployments."""
from __future__ import annotations

import base64
import ipaddress
import os
from urllib.parse import parse_qs, urlsplit


def _enabled(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in {"1", "true", "yes", "on"}


def validate_runtime_security() -> None:
    """Reject incomplete public deployment configuration before serving traffic.

    Local development remains available over loopback HTTP. Setting
    BANK_REQUIRE_HTTPS=true activates mandatory cloud invariants.
    """
    if not _enabled("BANK_REQUIRE_HTTPS"):
        return

    hosts = [host.strip() for host in os.getenv("BANK_ALLOWED_HOSTS", "").split(",") if host.strip()]
    if not hosts or "*" in hosts:
        raise RuntimeError("Cloud mode requires explicit BANK_ALLOWED_HOSTS; wildcard or empty hosts are forbidden.")
    if any("/" in host or " " in host for host in hosts):
        raise RuntimeError("BANK_ALLOWED_HOSTS must contain hostnames only, not URLs, paths or CIDRs.")

    if not _enabled("BANK_RATE_LIMIT_ENABLED"):
        raise RuntimeError("Cloud mode requires BANK_RATE_LIMIT_ENABLED=true.")
    if not _enabled("BANK_REQUIRE_TRANSFER_MFA"):
        raise RuntimeError("Cloud mode requires BANK_REQUIRE_TRANSFER_MFA=true.")
    if not _enabled("BANK_REQUIRE_ENCRYPTED_BACKUPS") or not _enabled("BANK_BACKUP_ENCRYPTION_ENABLED"):
        raise RuntimeError("Cloud mode requires encrypted backups to be enabled and mandatory.")

    key = os.getenv("BANK_BACKUP_ENCRYPTION_KEY", "").strip()
    try:
        raw_key = base64.b64decode(key.encode("ascii") + b"=" * (-len(key) % 4), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError) as exc:
        raise RuntimeError("Cloud mode requires a valid 32-byte base64url backup-encryption key.") from exc
    if len(raw_key) != 32:
        raise RuntimeError("Cloud mode requires a valid 32-byte base64url backup-encryption key.")

    raw_proxy_cidrs = os.getenv("BANK_TRUSTED_PROXY_CIDRS", "").strip()
    if not raw_proxy_cidrs:
        raise RuntimeError("Cloud mode requires exact BANK_TRUSTED_PROXY_CIDRS for the reverse proxy.")
    networks = []
    for item in raw_proxy_cidrs.split(","):
        try:
            network = ipaddress.ip_network(item.strip(), strict=False)
        except ValueError as exc:
            raise RuntimeError("BANK_TRUSTED_PROXY_CIDRS contains an invalid CIDR.") from exc
        if network.prefixlen == 0:
            raise RuntimeError("BANK_TRUSTED_PROXY_CIDRS must not trust the entire Internet (0.0.0.0/0 or ::/0).")
        networks.append(network)
    if not networks:
        raise RuntimeError("Cloud mode requires at least one trusted reverse-proxy network.")

    if not _enabled("BANK_REQUIRE_DATABASE_TLS"):
        raise RuntimeError("Cloud mode requires BANK_REQUIRE_DATABASE_TLS=true.")
    database_url = os.getenv("DATABASE_URL", "").strip()
    try:
        query = parse_qs(urlsplit(database_url).query, keep_blank_values=True)
    except ValueError as exc:
        raise RuntimeError("Cloud DATABASE_URL is malformed.") from exc
    if not database_url.startswith(("postgresql://", "postgres://")) or (query.get("sslmode") or [""])[-1].lower() != "verify-full":
        raise RuntimeError("Cloud mode requires PostgreSQL DATABASE_URL with sslmode=verify-full.")
