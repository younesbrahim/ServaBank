"""Validate and restore a SQLite or PostgreSQL backup."""
from __future__ import annotations
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

from backup_database import backup_database
from postgres_backup import restore_postgres_database
from backup_encryption import temporary_decrypted_archive, is_encrypted_backup

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "bankservices.db"
REQUIRED_TABLES = {"users", "clients", "accounts", "transactions", "ledger_entries", "audit_logs"}


def validate_backup(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Backup not found: {path}")
    with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as con:
        result = con.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise ValueError(f"Backup integrity check failed: {result}")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ValueError(f"Backup is missing required tables: {', '.join(sorted(missing))}")
        fk = con.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise ValueError(f"Backup contains foreign-key violations: {len(fk)}")


def restore_database(backup: Path, database: Path, confirmation: bool = False) -> Path | None:
    backup_path = Path(backup).expanduser()
    if is_encrypted_backup(backup_path):
        with temporary_decrypted_archive(backup_path) as decrypted:
            return restore_database(decrypted, database, confirmation)
    backup, database = backup_path.resolve(), Path(database).resolve()
    if backup == database:
        raise ValueError("Backup and target database must differ")
    validate_backup(backup)
    safety_copy = None
    if database.exists():
        if not confirmation:
            raise PermissionError("Restore requires explicit confirmation because it replaces the current database")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safety_copy = database.with_name(f"{database.stem}_before_restore_{stamp}{database.suffix}")
        backup_database(database, safety_copy)
    database.parent.mkdir(parents=True, exist_ok=True)
    temp = database.with_name(database.name + ".restore.tmp")
    temp.unlink(missing_ok=True)
    try:
        with sqlite3.connect(f"file:{backup.as_posix()}?mode=ro", uri=True) as src:
            with sqlite3.connect(temp) as dst:
                src.backup(dst)
        validate_backup(temp)
        temp.replace(database)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return safety_copy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--backend", choices=["auto", "sqlite", "postgresql"], default="auto")
    parser.add_argument("--database", type=Path, default=DEFAULT_DB, help="SQLite database path")
    parser.add_argument("--confirm-replace", action="store_true", help="Required for destructive restore")
    parser.add_argument("--pg-dump", default="pg_dump", help="pg_dump executable name or path")
    parser.add_argument("--pg-restore", default="pg_restore", help="pg_restore executable name or path")
    args = parser.parse_args()

    from dotenv import load_dotenv
    import os
    load_dotenv(ROOT / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    backend = args.backend
    if backend == "auto":
        backend = "postgresql" if url.startswith(("postgresql://", "postgres://")) else "sqlite"

    if backend == "postgresql":
        if not url:
            parser.error("DATABASE_URL is required for PostgreSQL restore")
        safety = restore_postgres_database(args.backup, url, args.confirm_replace, args.pg_dump, args.pg_restore)
        print(f"PostgreSQL database restored from: {args.backup.resolve()}")
        print(f"Previous database safety backup: {safety}")
    else:
        safety = restore_database(args.backup, args.database, args.confirm_replace)
        print(f"SQLite database restored from: {args.backup.resolve()}")
        if safety:
            print(f"Previous database preserved at: {safety}")

if __name__ == "__main__":
    main()
