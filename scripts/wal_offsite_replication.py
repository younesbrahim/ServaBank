"""Non-destructive replication of completed PostgreSQL WAL archive files.

This copies only PostgreSQL WAL segment and history files. It never removes a
source file, overwrites an existing different destination file, or claims that
an archive is PITR-complete merely because its files were copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # package import
    from .offsite_replication import ReplicationError, _copy_no_replace, sha256_file
except ImportError:  # pragma: no cover - command-line execution
    from offsite_replication import ReplicationError, _copy_no_replace, sha256_file

WAL_SEGMENT_RE = re.compile(r"^[0-9A-F]{24}$")
TIMELINE_HISTORY_RE = re.compile(r"^[0-9A-F]{8}\.history$")
BACKUP_HISTORY_RE = re.compile(r"^[0-9A-F]{24}\.[0-9A-F]{8}\.backup$")
RECEIPTS_DIR = ".bankservices-wal-manifests"


def classify_wal_file(name: str) -> str | None:
    """Return the recognized PostgreSQL archive filename class, or None."""
    if WAL_SEGMENT_RE.fullmatch(name):
        return "WAL_SEGMENT"
    if TIMELINE_HISTORY_RE.fullmatch(name):
        return "TIMELINE_HISTORY"
    if BACKUP_HISTORY_RE.fullmatch(name):
        return "BACKUP_HISTORY"
    return None


def _path_roots(source_dir: Path | str, destination_dir: Path | str) -> tuple[Path, Path]:
    raw_source = Path(source_dir).expanduser()
    raw_destination = Path(destination_dir).expanduser()
    if raw_source.is_symlink() or raw_destination.is_symlink():
        raise ReplicationError("WAL source and destination roots must not be symbolic links")
    source = raw_source.resolve()
    destination = raw_destination.resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"WAL archive source directory not found: {source}")
    if source == destination or source in destination.parents or destination in source.parents:
        raise ReplicationError("WAL source and off-site destination must be separate, non-nested directories")
    return source, destination


def _source_candidates(source: Path) -> list[tuple[Path, str]]:
    candidates: list[tuple[Path, str]] = []
    for path in sorted(source.iterdir(), key=lambda item: item.name):
        kind = classify_wal_file(path.name)
        if kind is None:
            continue  # Ignore PostgreSQL temp files and unrelated files.
        if path.is_symlink() or not path.is_file():
            raise ReplicationError(f"Recognized WAL archive entry must be a regular file: {path.name}")
        candidates.append((path, kind))
    return candidates


def _stable_sha256(path: Path) -> tuple[str, os.stat_result]:
    """Hash a file only if its size and modification metadata stay stable."""
    before = path.stat(follow_symlinks=False)
    digest = sha256_file(path)
    after = path.stat(follow_symlinks=False)
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or getattr(before, "st_ino", 0) != getattr(after, "st_ino", 0)
    ):
        raise ReplicationError(f"WAL archive file changed while being inspected: {path.name}")
    if after.st_size <= 0:
        raise ReplicationError(f"WAL archive file is empty: {path.name}")
    return digest, after


def _receipt_payload(path: Path, kind: str, digest: str, stat: os.stat_result) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "file_name": path.name,
        "file_kind": kind,
        "size_bytes": stat.st_size,
        "sha256": digest,
        "source_mtime_ns": stat.st_mtime_ns,
        "source_inode": getattr(stat, "st_ino", 0),
        "source_mtime_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        "replicated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def _receipt_core_matches(existing: Any, expected: dict[str, Any]) -> bool:
    if not isinstance(existing, dict):
        return False
    keys = ("schema_version", "file_name", "file_kind", "size_bytes", "sha256", "source_mtime_ns", "source_inode")
    return all(existing.get(key) == expected.get(key) for key in keys if key in expected)


def _read_receipt_if_valid(receipt_path: Path) -> dict[str, Any] | None:
    if receipt_path.is_symlink():
        raise ReplicationError(f"Refusing WAL receipt symlink: {receipt_path.name}")
    if not receipt_path.exists():
        return None
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReplicationError(f"Existing WAL receipt is invalid: {receipt_path.name}") from exc
    if not isinstance(receipt, dict):
        raise ReplicationError(f"Existing WAL receipt is not a JSON object: {receipt_path.name}")
    digest = receipt.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ReplicationError(f"Existing WAL receipt contains an invalid SHA-256: {receipt_path.name}")
    return receipt


def _receipt_matches_current_source(receipt: dict[str, Any], name: str, kind: str, stat: os.stat_result) -> bool:
    expected = {
        "schema_version": 1,
        "file_name": name,
        "file_kind": kind,
        "size_bytes": stat.st_size,
        "source_mtime_ns": stat.st_mtime_ns,
        "source_inode": getattr(stat, "st_ino", 0),
    }
    return _receipt_core_matches(receipt, expected)


def _write_receipt_no_replace(receipt_path: Path, payload: dict[str, Any]) -> str:
    """Create a small receipt without replacing an existing receipt."""
    if receipt_path.is_symlink():
        raise ReplicationError(f"Refusing WAL receipt symlink: {receipt_path.name}")
    if receipt_path.exists():
        try:
            existing = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReplicationError(f"Existing WAL receipt is invalid: {receipt_path.name}") from exc
        content_identity = {key: payload[key] for key in ("schema_version", "file_name", "file_kind", "size_bytes", "sha256")}
        if not _receipt_core_matches(existing, content_identity):
            raise ReplicationError(f"Existing WAL receipt does not match archive file: {receipt_path.name}")
        return "ALREADY_PRESENT"

    temporary = receipt_path.with_name(receipt_path.name + f".{uuid.uuid4().hex}.tmp")
    encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            temporary.chmod(0o600)
        try:
            if os.name == "nt":
                os.rename(temporary, receipt_path)
            else:
                os.link(temporary, receipt_path)
        except FileExistsError:
            try:
                existing = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ReplicationError(f"Concurrent WAL receipt is invalid: {receipt_path.name}") from exc
            content_identity = {key: payload[key] for key in ("schema_version", "file_name", "file_kind", "size_bytes", "sha256")}
            if not _receipt_core_matches(existing, content_identity):
                raise ReplicationError(f"Concurrent WAL receipt conflict: {receipt_path.name}")
            return "ALREADY_PRESENT"
        except OSError as exc:
            raise ReplicationError(
                "Off-site filesystem could not create a WAL receipt without overwrite; "
                "verify atomic file creation support on the destination share"
            ) from exc
        return "CREATED"
    finally:
        temporary.unlink(missing_ok=True)


def replicate_wal_archive(
    source_dir: Path | str,
    destination_dir: Path | str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy completed WAL/history files and SHA-256 receipts without deletion."""
    source, destination = _path_roots(source_dir, destination_dir)
    candidates = _source_candidates(source)
    if not dry_run:
        destination.mkdir(parents=True, exist_ok=True)
        if not destination.is_dir():
            raise ReplicationError("WAL off-site destination is not a directory")
    elif destination.exists() and not destination.is_dir():
        raise ReplicationError("WAL off-site destination exists but is not a directory")

    receipt_dir = destination / RECEIPTS_DIR
    if not dry_run:
        if receipt_dir.is_symlink():
            raise ReplicationError("WAL receipt directory must not be a symbolic link")
        receipt_dir.mkdir(mode=0o700, exist_ok=True)
        if not receipt_dir.is_dir():
            raise ReplicationError("WAL receipt path is not a directory")
        if os.name != "nt":
            receipt_dir.chmod(0o700)

    items: list[dict[str, Any]] = []
    for source_file, kind in candidates:
        target = destination / source_file.name
        if target.is_symlink():
            raise ReplicationError(f"Refusing destination WAL symlink: {target.name}")
        source_stat = source_file.stat(follow_symlinks=False)
        status = "DRY_RUN"
        receipt_status = "NOT_WRITTEN"

        # Fast path for immutable PostgreSQL archive files that were already
        # copied and receipted: metadata-only scan avoids hashing all old WAL
        # segments on every one-minute scheduled run. Full hashing remains
        # available through --verify-only.
        if not dry_run and target.exists():
            receipt_path = receipt_dir / (source_file.name + ".json")
            existing_receipt = _read_receipt_if_valid(receipt_path)
            if (
                existing_receipt is not None
                and _receipt_matches_current_source(existing_receipt, source_file.name, kind, source_stat)
                and target.is_file()
                and target.stat(follow_symlinks=False).st_size == source_stat.st_size
            ):
                items.append({
                    "file_name": source_file.name,
                    "file_kind": kind,
                    "size_bytes": source_stat.st_size,
                    "sha256": existing_receipt["sha256"],
                    "source_mtime_utc": datetime.fromtimestamp(source_stat.st_mtime, timezone.utc).isoformat(),
                    "status": "ALREADY_PRESENT",
                    "receipt": "ALREADY_PRESENT",
                    "verification": "METADATA_FAST_PATH__FULL_HASH_CHECK_AVAILABLE_WITH_VERIFY_ONLY",
                })
                continue

        digest, source_stat = _stable_sha256(source_file)
        if dry_run:
            if target.exists():
                if not target.is_file() or sha256_file(target) != digest:
                    raise FileExistsError(f"Off-site WAL file conflicts with source; refusing overwrite: {target.name}")
                status = "ALREADY_PRESENT"
        else:
            status = _copy_no_replace(source_file, target)
            # Verify remote bytes against the source digest captured before copy.
            if target.stat().st_size != source_stat.st_size or sha256_file(target) != digest:
                raise ReplicationError(f"Off-site WAL verification failed: {target.name}")
            after_copy = source_file.stat(follow_symlinks=False)
            if (
                after_copy.st_size != source_stat.st_size
                or after_copy.st_mtime_ns != source_stat.st_mtime_ns
            ):
                raise ReplicationError(f"Source WAL file changed during replication: {source_file.name}")
            receipt = _receipt_payload(source_file, kind, digest, source_stat)
            receipt_status = _write_receipt_no_replace(receipt_dir / (source_file.name + ".json"), receipt)
        items.append({
            "file_name": source_file.name,
            "file_kind": kind,
            "size_bytes": source_stat.st_size,
            "sha256": digest,
            "source_mtime_utc": datetime.fromtimestamp(source_stat.st_mtime, timezone.utc).isoformat(),
            "status": status,
            "receipt": receipt_status,
            "verification": "FULL_SHA256_DURING_REPLICATION",
        })

    newest_source_mtime = max(
        (source_file.stat(follow_symlinks=False).st_mtime for source_file, _ in candidates),
        default=None,
    )
    return {
        "status": "DRY_RUN" if dry_run else "COMPLETED",
        "source": str(source),
        "destination": str(destination),
        "files_found": len(candidates),
        "files_copied": sum(1 for item in items if item["status"] == "COPIED"),
        "files_already_present": sum(1 for item in items if item["status"] == "ALREADY_PRESENT"),
        "files": items,
        "newest_source_file_mtime_utc": (
            datetime.fromtimestamp(newest_source_mtime, timezone.utc).isoformat()
            if newest_source_mtime is not None else None
        ),
        "source_deleted": False,
        "destination_overwritten": False,
        "pitr_readiness": "NOT_ASSERTED__WAL_COPY_ALONE_DOES_NOT_PROVE_A_COMPLETE_RECOVERY_CHAIN",
    }


def verify_wal_archive(directory: Path | str) -> dict[str, Any]:
    """Verify recognized archive files against BankServices WAL SHA-256 receipts.

    This validates inventory integrity only; it does not prove WAL continuity,
    base-backup compatibility, or successful PostgreSQL recovery.
    """
    raw_root = Path(directory).expanduser()
    if raw_root.is_symlink():
        raise ReplicationError("WAL archive directory must not be a symbolic link")
    root = raw_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"WAL archive directory not found: {root}")
    receipt_dir = root / RECEIPTS_DIR
    if receipt_dir.is_symlink():
        raise ReplicationError("WAL receipt directory must not be a symbolic link")

    checked: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    source_mtimes: list[float] = []
    replicated_at_values: list[datetime] = []
    for path in sorted(root.iterdir(), key=lambda item: item.name):
        kind = classify_wal_file(path.name)
        if kind is None:
            continue
        try:
            if path.is_symlink() or not path.is_file():
                raise ReplicationError("Archive item is not a regular file")
            digest, stat = _stable_sha256(path)
            receipt_path = receipt_dir / (path.name + ".json")
            if receipt_path.is_symlink() or not receipt_path.is_file():
                raise ReplicationError("SHA-256 receipt is missing")
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            expected = {
                "schema_version": 1,
                "file_name": path.name,
                "file_kind": kind,
                "size_bytes": stat.st_size,
                "sha256": digest,
            }
            if not _receipt_core_matches(receipt, expected):
                raise ReplicationError("SHA-256 receipt does not match archive file")
            source_mtime_text = receipt.get("source_mtime_utc")
            replicated_text = receipt.get("replicated_at_utc")
            if not isinstance(source_mtime_text, str) or not isinstance(replicated_text, str):
                raise ReplicationError("WAL receipt timestamps are missing or malformed")
            source_mtime = datetime.fromisoformat(source_mtime_text.replace("Z", "+00:00"))
            replicated_at = datetime.fromisoformat(replicated_text.replace("Z", "+00:00"))
            if source_mtime.tzinfo is None or replicated_at.tzinfo is None:
                raise ReplicationError("WAL receipt timestamps must include a timezone")
            source_mtimes.append(source_mtime.timestamp())
            replicated_at_values.append(replicated_at)
            checked.append({"file_name": path.name, "file_kind": kind, "size_bytes": stat.st_size, "sha256": digest})
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, ReplicationError) as exc:
            errors.append({"file_name": path.name, "error": str(exc)})

    return {
        "status": ("VERIFICATION_FAILED" if errors else ("VERIFIED_INVENTORY" if checked else "EMPTY")),
        "directory": str(root),
        "files_checked": len(checked),
        "errors_count": len(errors),
        "files": checked,
        "errors": errors,
        "newest_source_file_mtime_utc": (
            datetime.fromtimestamp(max(source_mtimes), timezone.utc).isoformat()
            if source_mtimes else None
        ),
        "newest_replication_receipt_utc": max(replicated_at_values).isoformat() if replicated_at_values else None,
        "age_since_newest_archived_wal_seconds": (
            max(0, int(datetime.now(timezone.utc).timestamp() - max(source_mtimes)))
            if source_mtimes else None
        ),
        "pitr_readiness": "NOT_ASSERTED__RUN_POSTGRESQL_PG_VERIFYBACKUP_AND_A_REAL_RESTORE_DRILL",
    }
