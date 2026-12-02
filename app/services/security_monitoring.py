"""Read-only security posture summary for the privileged administrator console.

The source-IP heuristics are intentionally advisory. They do not automatically
block addresses, alter sessions, or replace a dedicated IDS/WAF.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.database import managed_connection


SOURCE_FAILURE_WARNING_THRESHOLD = 8
SOURCE_FAILURE_HIGH_THRESHOLD = 15


class SecurityMonitoringService:
    """Build bounded security metrics from authentication and security journals."""

    def inspect(self, *, hours: int = 24) -> dict[str, Any]:
        if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 168:
            raise ValueError("hours must be an integer between 1 and 168")

        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        now_epoch = now.timestamp()

        with managed_connection() as con:
            # Keep aggregates independent so joins cannot multiply counts.
            auth_counts = {
                row["event_type"]: int(row["count"] or 0)
                for row in con.execute(
                    "SELECT event_type, COUNT(*) AS count FROM security_events "
                    "WHERE created_at >= ? AND event_type IN (?, ?) GROUP BY event_type",
                    (cutoff, "AUTH_LOGIN_FAILED", "AUTH_LOGIN_SUCCESS"),
                ).fetchall()
            }
            severity_counts = {
                row["severity"]: int(row["count"] or 0)
                for row in con.execute(
                    "SELECT severity, COUNT(*) AS count FROM security_events "
                    "WHERE created_at >= ? GROUP BY severity",
                    (cutoff,),
                ).fetchall()
            }
            active_lockouts = int(
                con.execute(
                    "SELECT COUNT(*) FROM login_attempts WHERE locked_until > ?",
                    (now_epoch,),
                ).fetchone()[0]
                or 0
            )
            active_sessions = int(
                con.execute(
                    "SELECT COUNT(*) FROM auth_sessions WHERE revoked_at IS NULL AND expires_at > ?",
                    (now_epoch,),
                ).fetchone()[0]
                or 0
            )
            total_events = int(
                con.execute("SELECT COUNT(*) FROM security_events WHERE created_at >= ?", (cutoff,)).fetchone()[0]
                or 0
            )
            source_rows = con.execute(
                "SELECT source_ip, COUNT(*) AS failed_count, "
                "COUNT(DISTINCT details) AS distinct_username_count "
                "FROM security_events WHERE event_type=? AND created_at >= ? AND source_ip <> '' "
                "GROUP BY source_ip HAVING COUNT(*) >= 5 "
                "ORDER BY failed_count DESC, source_ip ASC LIMIT 10",
                ("AUTH_LOGIN_FAILED", cutoff),
            ).fetchall()
            recent_rows = con.execute(
                "SELECT e.id, e.event_type, e.severity, e.source_ip, e.created_at, u.username "
                "FROM security_events e LEFT JOIN users u ON u.id=e.user_id "
                "WHERE e.created_at >= ? ORDER BY e.id DESC LIMIT 12",
                (cutoff,),
            ).fetchall()

        failed = auth_counts.get("AUTH_LOGIN_FAILED", 0)
        successful = auth_counts.get("AUTH_LOGIN_SUCCESS", 0)
        high = severity_counts.get("HIGH", 0)
        critical = severity_counts.get("CRITICAL", 0)

        sources = []
        alerts: list[dict[str, str | int]] = []
        for row in source_rows:
            count = int(row["failed_count"] or 0)
            level = "HIGH" if count >= SOURCE_FAILURE_HIGH_THRESHOLD else "WARNING"
            item = {
                "source_ip": str(row["source_ip"]),
                "failed_count": count,
                "distinct_username_count": int(row["distinct_username_count"] or 0),
                "risk_level": level,
            }
            sources.append(item)
            if count >= SOURCE_FAILURE_WARNING_THRESHOLD:
                alerts.append({
                    "code": "SOURCE_LOGIN_FAILURE_BURST",
                    "severity": level,
                    "source_ip": item["source_ip"],
                    "count": count,
                    "message": "Repeated failed login attempts were observed from this source IP.",
                })

        if critical:
            alerts.insert(0, {
                "code": "CRITICAL_SECURITY_EVENTS",
                "severity": "CRITICAL",
                "count": critical,
                "message": "Critical security events were recorded during the selected window.",
            })
        if high:
            alerts.append({
                "code": "HIGH_SEVERITY_EVENTS",
                "severity": "HIGH",
                "count": high,
                "message": "High-severity security events were recorded during the selected window.",
            })
        if active_lockouts:
            alerts.append({
                "code": "ACTIVE_LOGIN_LOCKOUTS",
                "severity": "WARNING",
                "count": active_lockouts,
                "message": "One or more username/IP pairs are currently temporarily locked.",
            })

        return {
            "status": "UP",
            "read_only": True,
            "window_hours": hours,
            "generated_at": now.isoformat(timespec="seconds"),
            "metrics": {
                "failed_logins": failed,
                "successful_logins": successful,
                "active_lockouts": active_lockouts,
                "active_sessions": active_sessions,
                "high_severity_events": high,
                "critical_events": critical,
                "total_security_events": total_events,
                "sources_with_five_or_more_failures": len(sources),
            },
            "severity_breakdown": {
                level: severity_counts.get(level, 0)
                for level in ("INFO", "WARNING", "HIGH", "CRITICAL")
            },
            "source_failure_thresholds": {
                "warning": SOURCE_FAILURE_WARNING_THRESHOLD,
                "high": SOURCE_FAILURE_HIGH_THRESHOLD,
            },
            "top_failure_sources": sources,
            "alerts": alerts,
            "recent_events": [dict(row) for row in recent_rows],
        }
