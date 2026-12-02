"""Replicate completed PostgreSQL WAL files to a separate off-site directory."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

try:
    from .wal_offsite_replication import replicate_wal_archive, verify_wal_archive
except ImportError:  # pragma: no cover - command-line execution
    from wal_offsite_replication import replicate_wal_archive, verify_wal_archive

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(os.getenv("BANK_POSTGRES_WAL_ARCHIVE_DIR", "")) if os.getenv("BANK_POSTGRES_WAL_ARCHIVE_DIR", "").strip() else None)
    parser.add_argument("--destination", type=Path, default=Path(os.getenv("BANK_POSTGRES_WAL_OFFSITE_DIR", "")) if os.getenv("BANK_POSTGRES_WAL_OFFSITE_DIR", "").strip() else None)
    parser.add_argument("--dry-run", action="store_true", help="Validate and list files without copying")
    parser.add_argument("--verify-only", action="store_true", help="Verify destination files against SHA-256 receipts")
    args = parser.parse_args()

    try:
        if args.verify_only:
            if args.destination is None:
                parser.error("Set BANK_POSTGRES_WAL_OFFSITE_DIR or pass --destination for --verify-only")
            destination = args.destination if args.destination.is_absolute() else ROOT / args.destination
            result = verify_wal_archive(destination)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] == "VERIFIED_INVENTORY" else 2

        if args.source is None or args.destination is None:
            parser.error("Set BANK_POSTGRES_WAL_ARCHIVE_DIR and BANK_POSTGRES_WAL_OFFSITE_DIR in .env, or pass both paths")
        source = args.source if args.source.is_absolute() else ROOT / args.source
        destination = args.destination if args.destination.is_absolute() else ROOT / args.destination
        result = replicate_wal_archive(source, destination, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error_type": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
