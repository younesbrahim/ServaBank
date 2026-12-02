"""Create a consistent SQLite or PostgreSQL database backup."""
from __future__ import annotations
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

from postgres_backup import backup_postgres_database, validate_postgres_backup
from backup_manifest import write_backup_manifest

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "bankservices.db"


def backup_database(source: Path, destination: Path) -> Path:
    """SQLite online backup retained for tests and legacy local deployments."""
    source = source.resolve()
    destination = destination.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Database not found: {source}")
    if source == destination:
        raise ValueError("Backup destination must differ from the database")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing backup: {destination}")
    try:
        with sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True) as src:
            with sqlite3.connect(destination) as dst:
                src.backup(dst)
                check = dst.execute("PRAGMA integrity_check").fetchone()[0]
                if check != "ok":
                    raise RuntimeError(f"Backup integrity check failed: {check}")
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def main() -> None:
    import os
    from dotenv import load_dotenv
    from restore_database import validate_backup
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["auto", "sqlite", "postgresql"], default="auto")
    parser.add_argument("--database", type=Path, default=DEFAULT_DB, help="SQLite database path")
    configured_backup_dir = Path(os.getenv("BANK_BACKUP_DIR", "backups"))
    if not configured_backup_dir.is_absolute():
        configured_backup_dir = ROOT / configured_backup_dir
    parser.add_argument("--output", type=Path)
    parser.add_argument("--pg-dump", default="pg_dump", help="pg_dump executable name or path")
    parser.add_argument("--pg-restore", default="pg_restore", help="pg_restore executable name or path")
    args = parser.parse_args()

    url = os.getenv("DATABASE_URL", "").strip()
    backend = args.backend
    if backend == "auto":
        backend = "postgresql" if url.startswith(("postgresql://", "postgres://")) else "sqlite"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if backend == "postgresql":
        if not url:
            parser.error("DATABASE_URL is required for PostgreSQL backup")
        output = args.output or configured_backup_dir / f"bankservices_{stamp}.dump"
        result = backup_postgres_database(url, output, args.pg_dump)
        validate_postgres_backup(result, args.pg_restore)
        manifest = write_backup_manifest(result, "postgresql", None)
        print(f"PostgreSQL backup created and validated: {result}")
        print(f"SHA-256: {result}.sha256")
        print(f"Backup manifest: {manifest}")
    else:
        output = args.output or configured_backup_dir / f"bankservices_{stamp}.sqlite3"
        result = backup_database(args.database, output)
        validate_backup(result)
        manifest = write_backup_manifest(result, "sqlite", None)
        print(f"SQLite backup created and validated: {result}")
        print(f"Backup manifest: {manifest}")

if __name__ == "__main__":
    main()
