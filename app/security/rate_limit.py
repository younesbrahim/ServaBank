"""Bounded process-local request throttling for defense in depth.

This limiter is intentionally not presented as a distributed DDoS control. Put a
managed WAF/API gateway in front of every public deployment and configure these
limits there as well. The in-process limiter protects a single app worker from
simple bursts and complements the persistent login lockout table.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
import time


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class FixedWindowRateLimiter:
    def __init__(self, *, max_keys: int = 20_000) -> None:
        if not 100 <= max_keys <= 1_000_000:
            raise ValueError("max_keys must be between 100 and 1000000")
        self.max_keys = int(max_keys)
        self._entries: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self._lock = Lock()
        self._checks = 0

    def check(self, key: str, *, limit: int, window_seconds: int, now: float | None = None) -> RateLimitDecision:
        if not key or not 1 <= int(limit) <= 100_000 or not 1 <= int(window_seconds) <= 86_400:
            raise ValueError("Invalid rate-limit key or policy")
        instant = time.monotonic() if now is None else float(now)
        bucket = int(instant // int(window_seconds))
        window_end = (bucket + 1) * int(window_seconds)
        with self._lock:
            self._checks += 1
            entry = self._entries.get(key)
            if entry is None or entry[0] != bucket:
                count = 1
                self._entries[key] = (bucket, count)
                allowed = True
            else:
                count = entry[1] + 1
                self._entries[key] = (bucket, count)
                allowed = count <= limit
            self._entries.move_to_end(key)

            # Periodic bounded cleanup of old windows; avoid unbounded memory growth.
            if self._checks % 256 == 0:
                stale_before = bucket - 2
                for stale_key in list(self._entries.keys()):
                    if self._entries[stale_key][0] < stale_before:
                        self._entries.pop(stale_key, None)
            while len(self._entries) > self.max_keys:
                self._entries.popitem(last=False)

            remaining = max(0, limit - count)
            retry_after = max(1, int(window_end - instant + 0.999)) if not allowed else 0
            return RateLimitDecision(allowed, int(limit), remaining, retry_after)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._checks = 0


request_limiter = FixedWindowRateLimiter()


def request_limit_policy(method: str, path: str) -> tuple[str, int, int] | None:
    """Return (scope, limit, window seconds) for sensitive request classes."""
    verb = method.upper()
    if path in {"/api/health", "/api/health/live", "/api/health/ready"}:
        return None
    if path == "/api/auth/login" and verb == "POST":
        return ("auth-login", 10, 60)
    if path == "/api/auth/email-pin/request" and verb == "POST":
        return ("email-pin-request", 3, 3600)
    if path == "/api/auth/email-pin/verify" and verb == "POST":
        return ("email-pin-verify", 8, 300)
    if path.startswith("/api/auth/mfa/") and verb in {"POST", "PUT", "PATCH", "DELETE"}:
        return ("mfa", 8, 300)
    if path == "/api/customer/transfer-requests" and verb == "POST":
        return ("customer-transfer", 8, 60)
    if path.startswith("/api/customer/cards") and verb in {"POST", "DELETE"}:
        return ("customer-card", 8, 60)
    if path.startswith("/api/"):
        return ("api-general", 600, 60)
    return None
