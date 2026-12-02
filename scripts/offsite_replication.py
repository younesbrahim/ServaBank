"""Verified, non-destructive replication of BankServices backup archives.

Only complete `bankservices_*` archives with a valid JSON manifest are copied.
The source is never deleted and existing destination files are never replaced.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

try:  # Works both as `python scripts/replicate_backups.py` and package import.
    from .backup_encryption import verify_encrypted_file
except ImportError:  # pragma: no cover - exercised by the command-line entry point
    from backup_encryption import verify_encrypted_file

CHUNK_BYTES = 1024 * 1024
REQUIRED_SQLITE_TABLES = {"users", "clients", "accounts", "transactions", "ledger_entries", "audit_logs"}


class ReplicationError(RuntimeError):
    """A backup could not be safely validated or replicated."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_file(path: Path, label: str) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ReplicationError(f"{label} must be a regular file, not a symlink: {path.name}")
    return path.resolve()


def _contained(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _archive_backend(name: str) -> tuple[str, bool] | None:
    lowered = name.lower()
    encrypted = lowered.endswith(".enc")
    plain_name = lowered[:-4] if encrypted else lowered
    if plain_name.endswith(".sqlite3"):
        return "sqlite", encrypted
    if plain_name.endswith(".dump"):
        return "postgresql", encrypted
    return None


def _read_manifest(archive: Path) -> dict[str, Any]:
    manifest_path = _safe_file(archive.with_name(archive.name + ".json"), "Backup manifest")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReplicationError(f"Backup manifest is unreadable or invalid: {archive.name}.json") from exc
    if not isinstance(data, dict):
        raise ReplicationError("Backup manifest must contain a JSON object")
    if data.get("schema_version") != 1:
        raise ReplicationError("Unsupported backup manifest schema version")
    if data.get("archive") != archive.name:
        raise ReplicationError("Backup manifest archive name does not match the file")
    if data.get("backup_verification") != "PASSED":
        raise ReplicationError("Backup manifest does not record successful verification")
    drill = data.get("restore_drill")
    if isinstance(drill, dict) and drill.get("status") == "RESTORE_DRILL_FAILED":
        raise ReplicationError("Backup manifest records a failed restore drill; refusing off-site replication")
    return data


def _validate_sqlite_archive(archive: Path) -> None:
    try:
        uri_path = quote(archive.resolve().as_posix(), safe="/:")
        uri = f"file:{uri_path}?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise ReplicationError("SQLite backup integrity_check failed")
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            missing = REQUIRED_SQLITE_TABLES - tables
            if missing:
                raise ReplicationError(
                    "SQLite backup is missing required tables: " + ", ".join(sorted(missing))
                )
            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise ReplicationError(
                    f"SQLite backup contains {len(violations)} foreign-key violation(s)"
                )
    except sqlite3.DatabaseError as exc:
        raise ReplicationError("SQLite backup cannot be opened or validated") from exc


def _verify_checksum_sidecar(archive: Path, actual_digest: str, required: bool) -> Path | None:
    sidecar = archive.with_name(archive.name + ".sha256")
    if not sidecar.exists() and not sidecar.is_symlink():
        if required:
            raise ReplicationError(f"Required SHA-256 sidecar is missing: {sidecar.name}")
        return None
    _safe_file(sidecar, "SHA-256 sidecar")
    try:
        fields = sidecar.read_text(encoding="ascii").strip().split()
    except (OSError, UnicodeError) as exc:
        raise ReplicationError(f"SHA-256 sidecar is unreadable: {sidecar.name}") from exc
    expected = fields[0].lower() if fields else ""
    if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
        raise ReplicationError(f"SHA-256 sidecar is malformed: {sidecar.name}")
    if expected != actual_digest:
        raise ReplicationError(f"SHA-256 sidecar does not match archive: {archive.name}")
    if len(fields) > 1 and fields[-1] != archive.name:
        raise ReplicationError(f"SHA-256 sidecar filename does not match: {sidecar.name}")
    return sidecar


def validate_source_archive(archive: Path, encryption_key: bytes | None = None) -> dict[str, Any]:
    """Validate archive metadata, file digest and backend/encryption format."""
    archive = _safe_file(archive, "Backup archive")
    if not archive.name.startswith("bankservices_"):
        raise ReplicationError("Unrecognized backup archive name")
    backend_info = _archive_backend(archive.name)
    if backend_info is None:
        raise ReplicationError("Unsupported backup archive extension")
    backend, encrypted = backend_info
    manifest = _read_manifest(archive)
    expected_backend = "postgresql" if backend == "postgresql" else "sqlite"
    if manifest.get("backend") != expected_backend:
        raise ReplicationError("Backup manifest backend does not match archive extension")
    try:
        expected_size = int(manifest.get("size_bytes"))
    except (TypeError, ValueError) as exc:
        raise ReplicationError("Backup manifest size is invalid") from exc
    if expected_size != archive.stat().st_size:
        raise ReplicationError("Backup archive size does not match its manifest")
    actual_digest = sha256_file(archive)
    expected_digest = str(manifest.get("sha256", "")).lower()
    if len(expected_digest) != 64 or any(ch not in "0123456789abcdef" for ch in expected_digest):
        raise ReplicationError("Backup manifest SHA-256 is malformed")
    if actual_digest != expected_digest:
        raise ReplicationError("Backup archive SHA-256 does not match its manifest")

    encryption_meta = manifest.get("encryption")
    if not isinstance(encryption_meta, dict):
        raise ReplicationError("Backup manifest encryption metadata is missing")
    if encrypted:
        if encryption_meta.get("status") != "AES_256_GCM":
            raise ReplicationError("Encrypted archive is not marked AES-256-GCM in its manifest")
        verify_encrypted_file(archive, key=encryption_key)
    else:
        if encryption_meta.get("status") != "NOT_ENCRYPTED":
            raise ReplicationError("Plain archive encryption metadata is inconsistent")
        if backend == "sqlite":
            _validate_sqlite_archive(archive)
        else:
            with archive.open("rb") as stream:
                if stream.read(5) != b"PGDMP":
                    raise ReplicationError("PostgreSQL custom dump header is missing")

    sidecar = _verify_checksum_sidecar(
        archive,
        actual_digest,
        required=(backend == "postgresql" or encrypted),
    )
    return {
        "archive": archive.name,
        "backend": backend,
        "encrypted": encrypted,
        "size_bytes": expected_size,
        "sha256": actual_digest,
        "manifest": archive.name + ".json",
        "checksum": sidecar.name if sidecar else None,
    }


def _copy_no_replace(source: Path, destination: Path) -> str:
    """Copy via a private temp then atomically link into place without overwrite."""
    source = _safe_file(source, "Replication source file")
    if destination.is_symlink():
        raise ReplicationError(f"Refusing destination symlink: {destination.name}")
    if destination.exists():
        if not destination.is_file():
            raise ReplicationError(f"Destination is not a regular file: {destination.name}")
        if sha256_file(source) == sha256_file(destination):
            return "ALREADY_PRESENT"
        raise FileExistsError(
            f"Destination already contains different data; refusing overwrite: {destination.name}"
        )

    temporary = destination.with_name(destination.name + f".{uuid.uuid4().hex}.replication.tmp")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        digest = hashlib.sha256()
        with source.open("rb") as input_stream, os.fdopen(fd, "wb") as output_stream:
            for chunk in iter(lambda: input_stream.read(CHUNK_BYTES), b""):
                output_stream.write(chunk)
                digest.update(chunk)
            output_stream.flush()
            os.fsync(output_stream.fileno())
        if os.name != "nt":
            temporary.chmod(0o600)
        if digest.hexdigest() != sha256_file(source):
            raise ReplicationError(f"Copied bytes failed verification: {source.name}")
        try:
            # Windows rename refuses an existing destination; POSIX hard-link
            # creation is atomic and also refuses an existing destination.
            if os.name == "nt":
                os.rename(temporary, destination)
            else:
                os.link(temporary, destination)
        except FileExistsError:
            if destination.is_file() and sha256_file(destination) == digest.hexdigest():
                return "ALREADY_PRESENT"
            raise FileExistsError(f"Destination appeared during replication: {destination.name}")
        except OSError as exc:
            raise ReplicationError(
                "Destination filesystem could not atomically create a new file without overwrite; "
                "use a reliable local disk or SMB share and verify its file-operation support"
            ) from exc
        return "COPIED"
    finally:
        temporary.unlink(missing_ok=True)


def _candidate_archives(source_dir: Path) -> list[Path]:
    result: list[Path] = []
    for path in source_dir.glob("bankservices_*"):
        if path.is_symlink() or not path.is_file():
            continue
        if _archive_backend(path.name) is not None:
            result.append(path)
    return sorted(result, key=lambda item: item.name)


def replicate_backups(
    source_dir: Path | str,
    destination_dir: Path | str,
    *,
    dry_run: bool = False,
    encryption_key: bytes | None = None,
) -> dict[str, Any]:
    """Validate and mirror complete archives; never delete or overwrite data."""
    raw_source = Path(source_dir).expanduser()
    raw_destination = Path(destination_dir).expanduser()
    if raw_source.is_symlink() or raw_destination.is_symlink():
        raise ReplicationError("Source and destination roots must not be symbolic links")
    source = raw_source.resolve()
    destination = raw_destination.resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Local backup source directory not found: {source}")
    if source == destination or _contained(destination, source) or _contained(source, destination):
        raise ReplicationError("Off-site destination and local source must be separate, non-nested directories")
    destination.mkdir(parents=True, exist_ok=True)
    if not destination.is_dir():
        raise ReplicationError("Off-site destination is not a directory")

    archives = _candidate_archives(source)
    items: list[dict[str, Any]] = []
    for archive in archives:
        metadata = validate_source_archive(archive, encryption_key)
        companions = [archive]
        if metadata["checksum"]:
            companions.append(archive.with_name(metadata["checksum"]))
        companions.append(archive.with_name(metadata["manifest"]))
        statuses: dict[str, str] = {}
        if not dry_run:
            for companion in companions:
                statuses[companion.name] = _copy_no_replace(
                    companion, destination / companion.name
                )
            # Verify the off-site archive against the validated source digest.
            remote_archive = destination / archive.name
            if sha256_file(remote_archive) != metadata["sha256"]:
                raise ReplicationError(f"Off-site verification failed: {archive.name}")
        items.append({**metadata, "status": "DRY_RUN" if dry_run else "REPLICATED", "files": statuses})

    return {
        "status": "DRY_RUN" if dry_run else "COMPLETED",
        "source": str(source),
        "destination": str(destination),
        "archives_found": len(archives),
        "archives_replicated": sum(1 for item in items if item["status"] == "REPLICATED"),
        "archives": items,
        "source_deleted": False,
        "destination_overwritten": False,
    }
