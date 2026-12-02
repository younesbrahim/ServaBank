"""Read-only schema readiness checks used by health probes and operations tooling."""
from __future__ import annotations

from app.migrations.runner import MIGRATIONS


HISTORICAL_VERSIONS = (1, 2)
EXPECTED_SCHEMA_VERSIONS = tuple(sorted((*HISTORICAL_VERSIONS, *(int(item.VERSION) for item in MIGRATIONS))))
EXPECTED_SCHEMA_VERSION = max(EXPECTED_SCHEMA_VERSIONS)


def inspect_schema_readiness(connection) -> dict:
    """Compare the database migration ledger with the schema supported by this build.

    This function is deliberately read-only: readiness probes must never run
    migrations or otherwise mutate the database.
    """
    try:
        rows = connection.execute(
            "SELECT version FROM bank_schema_migrations ORDER BY version ASC"
        ).fetchall()
    except Exception as exc:
        return {
            "ready": False,
            "reason": "MIGRATION_LEDGER_UNAVAILABLE",
            "current_version": None,
            "expected_version": EXPECTED_SCHEMA_VERSION,
            "missing_versions": list(EXPECTED_SCHEMA_VERSIONS),
            "unsupported_versions": [],
            "error_type": type(exc).__name__,
        }

    applied: set[int] = set()
    try:
        for row in rows:
            value = row["version"] if hasattr(row, "keys") else row[0]
            applied.add(int(value))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        return {
            "ready": False,
            "reason": "MIGRATION_LEDGER_INVALID",
            "current_version": None,
            "expected_version": EXPECTED_SCHEMA_VERSION,
            "missing_versions": list(EXPECTED_SCHEMA_VERSIONS),
            "unsupported_versions": [],
            "error_type": type(exc).__name__,
        }

    expected = set(EXPECTED_SCHEMA_VERSIONS)
    missing = sorted(expected - applied)
    unsupported = sorted(applied - expected)
    current = max(applied) if applied else 0
    ready = not missing and not unsupported
    return {
        "ready": ready,
        "reason": None if ready else "SCHEMA_VERSION_MISMATCH",
        "current_version": current,
        "expected_version": EXPECTED_SCHEMA_VERSION,
        "missing_versions": missing,
        "unsupported_versions": unsupported,
    }
