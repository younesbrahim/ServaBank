"""Create, verify, restore-drill and safely rotate scheduled BankServices backups."""
from __future__ import annotations

import argparse
import os
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
from backup_database import backup_database
from backup_policy import ensure_minimum_free_space, rotate_backups
from postgres_backup import backup_postgres_database, validate_postgres_backup
from restore_drill import sqlite_restore_drill, postgres_restore_drill
from restore_database import validate_backup
from backup_manifest import write_backup_manifest
from backup_encryption import encrypt_file, verify_encrypted_file, temporary_decrypted_archive, enforce_backup_encryption_policy

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    configured_backup_dir = Path(os.getenv("BANK_BACKUP_DIR", "backups"))
    if not configured_backup_dir.is_absolute():
        configured_backup_dir = ROOT / configured_backup_dir
    parser.add_argument("--output-dir", type=Path, default=configured_backup_dir)
    parser.add_argument(
        "--retention-days", type=int,
        default=int(os.getenv("BANK_BACKUP_RETENTION_DAYS", "30")),
    )
    parser.add_argument(
        "--minimum-backups", type=int,
        default=int(os.getenv("BANK_BACKUP_MINIMUM_COUNT", "7")),
        help="Always preserve at least this many archives per backend",
    )
    parser.add_argument(
        "--minimum-free-mb", type=int,
        default=int(os.getenv("BANK_BACKUP_MIN_FREE_MB", "256")),
        help="Required free space on the backup target; 0 disables the reserve check",
    )
    parser.add_argument(
        "--skip-restore-drill", action="store_true",
        help="Skip isolated restore validation (not recommended)",
    )
    parser.add_argument("--pg-dump", default="pg_dump")
    parser.add_argument("--pg-restore", default="pg_restore")
    parser.add_argument(
        "--encrypt", action="store_true",
        default=os.getenv("BANK_BACKUP_ENCRYPTION_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"},
        help="Encrypt the verified archive with AES-256-GCM before it is retained (key from BANK_BACKUP_ENCRYPTION_KEY)",
    )
    args = parser.parse_args()

    if args.retention_days < 1:
        parser.error("--retention-days must be at least 1")
    if args.minimum_backups < 1:
        parser.error("--minimum-backups must be at least 1")
    if args.minimum_free_mb < 0:
        parser.error("--minimum-free-mb cannot be negative")
    try:
        enforce_backup_encryption_policy(args.encrypt)
    except RuntimeError as exc:
        parser.error(str(exc))

    url = os.getenv("DATABASE_URL", "").strip()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    estimated_bytes = 0
    if not url.startswith(("postgresql://", "postgres://")):
        source_db = Path(os.getenv("BANKSERVICES_DB_PATH", ROOT / "bankservices.db"))
        if source_db.is_file():
            # SQLite online backups are approximately the size of the main DB.
            estimated_bytes = int(source_db.stat().st_size * 1.05)
    disk = ensure_minimum_free_space(args.output_dir, args.minimum_free_mb, estimated_bytes)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if url.startswith(("postgresql://", "postgres://")):
        output = args.output_dir / f"bankservices_{stamp}.dump"
        backup_postgres_database(url, output, args.pg_dump)
        validate_postgres_backup(output, args.pg_restore)
        result = {
            "status": "BACKUP_VERIFIED",
            "backend": "postgresql",
            "archive": str(output),
            "sha256": str(output) + ".sha256",
        }
        if not args.skip_restore_drill:
            if os.getenv("BANK_POSTGRES_RESTORE_DRILL_ALLOW_CREATE_DROP", "") != "1":
                # Do not attempt server-side CREATE/DROP DATABASE operations by
                # default. The backup itself remains verified; the dashboard
                # records that restoreability has not yet been confirmed.
                result["restore_drill"] = {
                    "status": "NOT_RUN",
                    "reason": "POSTGRES_RESTORE_DRILL_OPT_IN_REQUIRED",
                }
            else:
                try:
                    result["restore_drill"] = postgres_restore_drill(output, url, args.pg_restore)
                except Exception as exc:
                    result["restore_drill"] = {"status": "RESTORE_DRILL_FAILED", "error_type": type(exc).__name__}
                    result["restore_drill_error"] = type(exc).__name__
    else:
        db = Path(os.getenv("BANKSERVICES_DB_PATH", ROOT / "bankservices.db"))
        output = args.output_dir / f"bankservices_{stamp}.sqlite3"
        backup_database(db, output)
        validate_backup(output)
        result = {"status": "BACKUP_VERIFIED", "backend": "sqlite", "archive": str(output)}
        if not args.skip_restore_drill:
            try:
                result["restore_drill"] = sqlite_restore_drill(output)
            except Exception as exc:
                result["restore_drill"] = {"status": "RESTORE_DRILL_FAILED", "error_type": type(exc).__name__}
                result["restore_drill_error"] = type(exc).__name__

    if args.skip_restore_drill:
        result["status"] = "BACKUP_VERIFIED_RESTORE_DRILL_SKIPPED"
    drill_failed = False
    if not args.skip_restore_drill:
        drill = result.get("restore_drill") or {}
        # NOT_RUN (for example, PostgreSQL opt-in not enabled) is a warning
        # recorded in the manifest, not a reason to discard a verified backup.
        # A drill that actually ran and failed is a hard stop for rotation.
        drill_failed = drill.get("status") == "RESTORE_DRILL_FAILED"
    backend = "postgresql" if url.startswith(("postgresql://", "postgres://")) else "sqlite"
    encrypted = False
    if args.encrypt:
        # Keep the plaintext source until the encrypted output authenticates and
        # can be decrypted into a private temporary file for backend validation.
        encrypted_output = output.with_name(output.name + ".enc")
        encrypt_file(output, encrypted_output)
        verify_encrypted_file(encrypted_output)
        with temporary_decrypted_archive(encrypted_output) as decrypted:
            if backend == "postgresql":
                validate_postgres_backup(decrypted, args.pg_restore)
            else:
                validate_backup(decrypted)
        # Only after authenticated round-trip validation remove the plaintext
        # archive and its optional PostgreSQL checksum sidecar.
        output.unlink()
        Path(str(output) + ".sha256").unlink(missing_ok=True)
        output = encrypted_output
        encrypted = True
        result["archive"] = str(output)
        result["sha256"] = str(output) + ".sha256"
        result["encryption"] = "AES_256_GCM"

    manifest = write_backup_manifest(
        output,
        backend,
        result.get("restore_drill"),
        encryption={"algorithm": "AES-256-GCM"} if encrypted else None,
    )
    result["manifest"] = str(manifest)
    if drill_failed:
        raise RuntimeError(
            "Backup archive was created and verified, but the isolated restore drill failed; "
            f"the archive and failure manifest were preserved: {manifest.name}"
        )
    result["disk_preflight"] = disk
    result["retention_days"] = args.retention_days
    result["minimum_backups_per_backend"] = args.minimum_backups
    result["deleted_old_backups"] = rotate_backups(
        args.output_dir,
        retention_days=args.retention_days,
        minimum_per_backend=args.minimum_backups,
    )
    print(result)


if __name__ == "__main__":
    main()
