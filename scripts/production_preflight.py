"""Read-only production deployment gate for PostgreSQL, security and recovery readiness.

Run after configuring the production environment and before opening user traffic:
    python scripts/production_preflight.py
The command does not apply migrations, modify business data, create backups or
change retention. It exits non-zero when a required check does not pass.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def finalize_report(version: str, checks: list[dict]) -> dict:
    required_failures = [item for item in checks if item.get("required", True) and item.get("status") != "PASS"]
    return {
        "status": "READY" if not required_failures else "NOT_READY",
        "version": version,
        "read_only": True,
        "required_check_count": sum(1 for item in checks if item.get("required", True)),
        "failed_check_count": len(required_failures),
        "checks": checks,
    }


def run_preflight() -> dict:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")

    from app.build_info import VERSION
    from app.database import DB_BACKEND, connect, pool_stats, close_pool
    from app.security.runtime_policy import validate_runtime_security
    from app.services.schema_readiness import inspect_schema_readiness
    from app.services.backup_monitor import BackupMonitoringService
    from scripts.restore_drill import _verify_financial_integrity

    checks: list[dict] = []

    def add(name: str, status: str, summary: str, **details) -> None:
        checks.append({"name": name, "status": status, "required": True, "summary": summary, **details})

    if DB_BACKEND != "postgresql":
        add("database_backend", "FAIL", "Production requires PostgreSQL; SQLite is supported only for tests and legacy local workflows.")
        return finalize_report(VERSION, checks)
    add("database_backend", "PASS", "PostgreSQL backend selected.")

    https = os.getenv("BANK_REQUIRE_HTTPS", "false").strip().lower() in {"1", "true", "yes", "on"}
    tls = os.getenv("BANK_REQUIRE_DATABASE_TLS", "false").strip().lower() in {"1", "true", "yes", "on"}
    try:
        if not https or not tls:
            raise RuntimeError("BANK_REQUIRE_HTTPS and BANK_REQUIRE_DATABASE_TLS must both be true.")
        validate_runtime_security()
        add("runtime_security", "PASS", "Cloud ingress, MFA, rate limits, trusted proxy, backup encryption and database TLS policy are configured.")
    except Exception as exc:
        add("runtime_security", "FAIL", str(exc)[:240])

    con = None
    try:
        con = connect()
        con.execute("SELECT 1").fetchone()
        schema = inspect_schema_readiness(con)
        if schema["ready"]:
            add("schema", "PASS", "Database migration ledger matches this application build.", current_version=schema["current_version"], expected_version=schema["expected_version"])
        else:
            add("schema", "FAIL", "Database schema is not supported by this application build.", current_version=schema["current_version"], expected_version=schema["expected_version"], missing_versions=schema["missing_versions"], unsupported_versions=schema["unsupported_versions"])
        financial = _verify_financial_integrity(con)
        add("financial_integrity", "PASS", "Ledger journals, customer account balances and audit hash chain verified.", **financial)
        add("database_connection", "PASS", "PostgreSQL accepts a read-only SELECT 1 probe.")
    except Exception as exc:
        add("database_connection_or_integrity", "FAIL", f"Read-only database validation failed ({type(exc).__name__}).")
    finally:
        if con is not None:
            con.close()
        close_pool()

    try:
        backup = BackupMonitoringService().inspect()
        backup_ok = backup.get("status") == "UP" and backup.get("metrics", {}).get("restore_drill_passed_count", 0) >= 1
        if backup_ok:
            add(
                "backup_recovery",
                "PASS",
                "Backup inventory is healthy and at least one restore drill is recorded as passed.",
                backup_count=backup.get("metrics", {}).get("backup_count", 0),
                verified_count=backup.get("metrics", {}).get("verified_count", 0),
                restore_drill_passed_count=backup.get("metrics", {}).get("restore_drill_passed_count", 0),
            )
        else:
            add(
                "backup_recovery",
                "FAIL",
                "Backup inventory must be healthy and include at least one successful restore drill.",
                backup_status=backup.get("status"),
                alerts=[item.get("code") for item in backup.get("alerts", [])[:20]],
            )
    except Exception as exc:
        add("backup_recovery", "FAIL", f"Backup inventory check failed ({type(exc).__name__}).")

    return finalize_report(VERSION, checks)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON only")
    args = parser.parse_args()
    try:
        report = run_preflight()
    except Exception as exc:
        report = finalize_report("unknown", [{
            "name": "preflight_execution",
            "status": "FAIL",
            "required": True,
            "summary": f"Preflight could not complete ({type(exc).__name__}).",
        }])
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"SEREVA BANK production preflight: {report['status']} (version {report['version']})")
        for item in report["checks"]:
            print(f"[{item['status']}] {item['name']}: {item['summary']}")
        print(f"Required checks: {report['required_check_count']}; failed: {report['failed_check_count']}")
        print("Read-only: no migrations, financial postings, backup rotation or restores were performed.")
    return 0 if report["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
