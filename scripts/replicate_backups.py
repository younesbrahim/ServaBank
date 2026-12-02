"""Replicate verified BankServices backups to a separate disk or network share."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

try:
    from .offsite_replication import replicate_backups
except ImportError:  # pragma: no cover - command-line execution
    from offsite_replication import replicate_backups

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    source_default = os.getenv("BANK_BACKUP_DIR", "backups")
    destination_default = os.getenv("BANK_BACKUP_OFFSITE_DIR", "").strip()
    source = Path(source_default)
    if not source.is_absolute():
        source = ROOT / source
    parser.add_argument("--source", type=Path, default=source)
    parser.add_argument("--destination", type=Path, default=Path(destination_default) if destination_default else None)
    parser.add_argument("--dry-run", action="store_true", help="Validate and list archives without copying")
    args = parser.parse_args()
    if args.destination is None:
        parser.error("Set BANK_BACKUP_OFFSITE_DIR in .env or pass --destination")
    destination = args.destination
    if not destination.is_absolute():
        destination = ROOT / destination
    try:
        result = replicate_backups(args.source, destination, dry_run=args.dry_run)
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error_type": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
