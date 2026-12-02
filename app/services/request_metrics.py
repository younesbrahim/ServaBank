"""Bounded, process-local HTTP request metrics without request payload retention."""
from __future__ import annotations

from collections import Counter, deque
import re
from threading import Lock
from typing import Any


class RequestMetrics:
    """Keep a bounded rolling sample of API timings and lifetime request count.

    Only HTTP method, route template, status code and elapsed milliseconds are
    retained. Query strings, path parameters, headers, bodies and IP addresses
    are deliberately excluded.
    """

    def __init__(self, *, max_samples: int = 2000, slow_threshold_ms: float = 1000.0):
        if not 1 <= int(max_samples) <= 100_000:
            raise ValueError("max_samples must be between 1 and 100000")
        if not 1 <= float(slow_threshold_ms) <= 120_000:
            raise ValueError("slow_threshold_ms must be between 1 and 120000")
        self.max_samples = int(max_samples)
        self.slow_threshold_ms = float(slow_threshold_ms)
        self._samples: deque[dict[str, Any]] = deque(maxlen=self.max_samples)
        self._total_requests = 0
        self._lock = Lock()

    def record(self, *, method: str, route: str, status_code: int, duration_ms: float) -> None:
        # Normalize labels and bound their sizes to prevent unbounded metric keys.
        method = str(method).upper()[:12]
        route = str(route) if route else "unmatched"
        # Defense in depth: strip URL suffixes and redact path segments that look
        # like record IDs, email addresses, UUIDs or opaque long tokens.
        route = route.split("?", 1)[0].split("#", 1)[0]
        if not route.startswith("/"):
            route = "unmatched"
        else:
            safe_segments = []
            for segment in route.split("/"):
                is_uuid = bool(re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}", segment))
                if segment.isdigit() or is_uuid or "@" in segment or len(segment) > 64:
                    safe_segments.append("{param}")
                else:
                    safe_segments.append(segment)
            route = "/".join(safe_segments)[:180]
        try:
            status = int(status_code)
        except (TypeError, ValueError):
            status = 500
        try:
            elapsed = max(0.0, min(float(duration_ms), 3_600_000.0))
        except (TypeError, ValueError):
            elapsed = 0.0
        sample = {
            "method": method,
            "route": route,
            "status_code": status,
            "duration_ms": round(elapsed, 3),
        }
        with self._lock:
            self._total_requests += 1
            self._samples.append(sample)

    @staticmethod
    def _percentile(values: list[float], percentile: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        # Nearest-rank percentile; stable and dependency-free.
        index = max(0, min(len(ordered) - 1, int((percentile / 100.0) * len(ordered) + 0.999999) - 1))
        return round(ordered[index], 3)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            samples = list(self._samples)
            total_requests = self._total_requests

        durations = [item["duration_ms"] for item in samples]
        by_route: dict[str, list[dict[str, Any]]] = {}
        for item in samples:
            by_route.setdefault(item["route"], []).append(item)

        slow_routes = []
        for route, items in by_route.items():
            slow_items = [item for item in items if item["duration_ms"] >= self.slow_threshold_ms]
            if slow_items:
                slow_routes.append({
                    "route": route,
                    "method": items[0]["method"] if len({x['method'] for x in items}) == 1 else "MIXED",
                    "requests": len(items),
                    "slow_requests": len(slow_items),
                    "average_ms": round(sum(x["duration_ms"] for x in items) / len(items), 3),
                    "max_ms": round(max(x["duration_ms"] for x in items), 3),
                })
        slow_routes.sort(key=lambda item: (item["slow_requests"], item["max_ms"]), reverse=True)

        status_counts = Counter(
            "2xx" if 200 <= item["status_code"] < 300 else
            "3xx" if 300 <= item["status_code"] < 400 else
            "4xx" if 400 <= item["status_code"] < 500 else
            "5xx" if 500 <= item["status_code"] < 600 else "other"
            for item in samples
        )
        return {
            "window_capacity": self.max_samples,
            "sample_count": len(samples),
            "requests_total_since_start": total_requests,
            "status_counts": {key: status_counts.get(key, 0) for key in ("2xx", "3xx", "4xx", "5xx", "other")},
            "slow_threshold_ms": self.slow_threshold_ms,
            "slow_requests": sum(1 for value in durations if value >= self.slow_threshold_ms),
            "duration_ms": {
                "average": round(sum(durations) / len(durations), 3) if durations else 0.0,
                "p50": self._percentile(durations, 50),
                "p95": self._percentile(durations, 95),
                "max": round(max(durations), 3) if durations else 0.0,
            },
            "slow_routes": slow_routes[:10],
            "scope": "process-local rolling sample; not cluster-wide",
        }


request_metrics = RequestMetrics()
