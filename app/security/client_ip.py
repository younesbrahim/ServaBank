"""Resolve client IPs without trusting caller-controlled forwarding headers."""
from __future__ import annotations

import ipaddress
import logging
import os
from functools import lru_cache

from fastapi import Request

logger = logging.getLogger("sereva.network")


@lru_cache(maxsize=1)
def _trusted_networks():
    raw = os.getenv("BANK_TRUSTED_PROXY_CIDRS", "").strip()
    networks = []
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError as exc:
            raise RuntimeError("BANK_TRUSTED_PROXY_CIDRS contains an invalid network") from exc
    return tuple(networks)


def _is_trusted(address: ipaddress._BaseAddress) -> bool:
    return any(address in network for network in _trusted_networks())


def client_ip(request: Request) -> str:
    """Use X-Forwarded-For only when the direct peer is explicitly trusted.

    Walk the proxy chain right-to-left and return the first untrusted hop. If a
    trusted proxy is not configured, forwarded headers are ignored entirely.
    """
    peer_text = request.client.host if request.client else "unknown"
    try:
        peer = ipaddress.ip_address(peer_text)
    except ValueError:
        return peer_text[:64] or "unknown"
    if not _is_trusted(peer):
        return str(peer)

    forwarded = request.headers.get("x-forwarded-for", "")
    candidates = []
    for item in forwarded.split(",")[:20]:
        try:
            candidates.append(ipaddress.ip_address(item.strip()))
        except ValueError:
            continue
    for candidate in reversed(candidates):
        if not _is_trusted(candidate):
            return str(candidate)
    return str(candidates[0]) if candidates else str(peer)
