"""Conservative disk preflight and retention policy for scheduled backups.

Only recognized archives are eligible for rotation. A minimum number is
retained per backend; matching SHA-256 sidecars and JSON manifests are removed
only when their corresponding expired archive is successfully deleted.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

MIB = 1024 * 1024
ARCHIVE_SUFFIXES = (".dump", ".sqlite3", ".dump.enc", ".sqlite3.enc")


def ensure_minimum_free_space(
    directory: Path,
    minimum_free_mb: int = 256,
    estimated_backup_bytes: int = 0,
) -> dict[str, int]:
    """Fail before a backup when the target volume is below its safety reserve.

    `minimum_free_mb=0` disables the configured reserve. An optional source-size
    estimate can be supplied for SQLite so the backup copy itself is budgeted.
    """
    if isinstance(minimum_free_mb, bool) or not isinstance(minimum_free_mb, int) or minimum_free_mb < 0:
        raise ValueError("minimum_free_mb must be a non-negative integer")
    if isinstance(estimated_backup_bytes, bool) or not isinstance(estimated_backup_bytes, int) or estimated_backup_bytes < 0:
        raise ValueError("estimated_backup_bytes must be a non-negative integer")

    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(directory).free
    reserve_bytes = minimum_free_mb * MIB + estimated_backup_bytes
    result = {
        "free_bytes": int(free_bytes),
        "required_free_bytes": int(reserve_bytes),
        "minimum_free_mb": minimum_free_mb,
        "estimated_backup_bytes": estimated_backup_bytes,
    }
    if free_bytes < reserve_bytes:
        required_mb = reserve_bytes / MIB
        available_mb = free_bytes / MIB
        raise OSError(
            f"Insufficient free space for a safe backup: {available_mb:.1f} MiB available, "
            f"at least {required_mb:.1f} MiB required. Free disk space or change the backup target."
        )
    return result


def rotate_backups(
    directory: Path,
    retention_days: int = 30,
    minimum_per_backend: int = 7,
    *,
    now: float | None = None,
) -> list[str]:
    """Delete expired archives without ever dropping below the minimum count.

    The latest `minimum_per_backend` SQLite archives and PostgreSQL archives
    are always preserved. Unknown files, temporary files and unrelated user
    files are untouched; only a deleted archive's matching sidecars are removed.
    """
    if isinstance(retention_days, bool) or not isinstance(retention_days, int) or retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    if isinstance(minimum_per_backend, bool) or not isinstance(minimum_per_backend, int) or minimum_per_backend < 1:
        raise ValueError("minimum_per_backend must be at least 1")

    directory = directory.resolve()
    if not directory.exists():
        return []
    current_time = time.time() if now is None else float(now)
    cutoff = current_time - retention_days * 86400
    deleted: list[str] = []

    for patterns in (("bankservices_*.sqlite3", "bankservices_*.sqlite3.enc"), ("bankservices_*.dump", "bankservices_*.dump.enc")):
        by_backend = {
            path.resolve(): path
            for pattern in patterns
            for path in directory.glob(pattern)
            if path.is_file() and not path.is_symlink()
        }
        archives = sorted(
            by_backend.values(),
            key=lambda path: (path.stat().st_mtime, path.name),
            reverse=True,
        )
        protected = {path.resolve() for path in archives[:minimum_per_backend]}
        for archive in archives:
            if archive.resolve() in protected or archive.stat().st_mtime >= cutoff:
                continue
            archive.unlink()
            deleted.append(archive.name)
            for suffix in (".sha256", ".json"):
                sidecar = archive.with_name(archive.name + suffix)
                if sidecar.is_file() and not sidecar.is_symlink():
                    sidecar.unlink()
                    deleted.append(sidecar.name)
    return deleted
