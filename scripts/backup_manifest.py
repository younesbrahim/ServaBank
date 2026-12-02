"""Write a compact, atomic metadata manifest after a backup is verified."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_backup_manifest(
    archive: Path,
    backend: str,
    restore_drill: dict | None,
    encryption: dict | None = None,
) -> Path:
    """Write `<archive>.json` without replacing any existing manifest."""
    archive = Path(archive).expanduser()
    if archive.is_symlink():
        raise FileNotFoundError(f"Backup archive must not be a symbolic link: {archive.name}")
    archive = archive.resolve()
    if backend not in {"sqlite", "postgresql"}:
        raise ValueError("backend must be sqlite or postgresql")
    if not archive.is_file():
        raise FileNotFoundError(f"Backup archive not found: {archive.name}")
    manifest = archive.with_name(archive.name + ".json")
    if manifest.exists() or manifest.is_symlink():
        raise FileExistsError(f"Refusing to overwrite backup manifest: {manifest.name}")

    drill_status = "NOT_RUN"
    drill_counts = None
    if restore_drill:
        drill_status = str(restore_drill.get("status", "UNKNOWN"))
        drill_counts = restore_drill.get("row_counts")
    payload = {
        "schema_version": 1,
        "archive": archive.name,
        "backend": backend,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "size_bytes": archive.stat().st_size,
        "sha256": sha256_file(archive),
        "backup_verification": "PASSED",
        "encryption": ({
            "status": "AES_256_GCM",
            "format": "BSBKENC1",
            "key_env": "BANK_BACKUP_ENCRYPTION_KEY",
        } if encryption else {"status": "NOT_ENCRYPTED"}),
        "restore_drill": {
            "status": drill_status,
            "row_counts": drill_counts,
            "error_type": (restore_drill or {}).get("error_type"),
            "reason": str((restore_drill or {}).get("reason", ""))[:120] or None,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    temporary = manifest.with_name(manifest.name + f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            temporary.chmod(0o600)
        os.replace(temporary, manifest)
        return manifest
    finally:
        temporary.unlink(missing_ok=True)
