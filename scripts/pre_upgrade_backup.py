"""Create and validate a SQLite safety backup before applying app migrations."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from backup_database import backup_database
from restore_database import validate_backup
from backup_manifest import write_backup_manifest
from backup_encryption import encrypt_file, verify_encrypted_file, temporary_decrypted_archive, enforce_backup_encryption_policy

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    load_dotenv(ROOT / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    if url.startswith(("postgresql://", "postgres://")):
        print("PostgreSQL pre-upgrade backup is handled by scripts/pre_upgrade_backup.ps1")
        return 0
    encrypted = os.getenv("BANK_BACKUP_ENCRYPTION_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    # Enforce the policy before creating a plaintext pre-upgrade archive.
    enforce_backup_encryption_policy(encrypted)
    database = Path(os.getenv("BANKSERVICES_DB_PATH", ROOT / "bankservices.db"))
    if not database.is_absolute():
        database = ROOT / database
    if not database.is_file():
        print("No existing SQLite database; pre-upgrade backup skipped for first startup.")
        return 0
    destination_dir = Path(os.getenv("BANK_BACKUP_DIR", "backups"))
    if not destination_dir.is_absolute():
        destination_dir = ROOT / destination_dir
    destination_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    destination = destination_dir / f"bankservices_preupgrade_{stamp}.sqlite3"
    result = backup_database(database, destination)
    validate_backup(result)
    if encrypted:
        encrypted_result = Path(str(result) + ".enc")
        encrypt_file(result, encrypted_result)
        verify_encrypted_file(encrypted_result)
        with temporary_decrypted_archive(encrypted_result) as decrypted:
            validate_backup(decrypted)
        result.unlink()
        result = encrypted_result
    manifest = write_backup_manifest(result, "sqlite", None, encryption={"algorithm": "AES-256-GCM"} if encrypted else None)
    print(f"PRE-UPGRADE BACKUP VERIFIED: {result}")
    print(f"Backup manifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
