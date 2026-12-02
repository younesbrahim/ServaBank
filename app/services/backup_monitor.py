"""Read-only backup inventory and health assessment for the admin console."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_GLOBS = ("bankservices_*.sqlite3", "bankservices_*.dump", "bankservices_*.sqlite3.enc", "bankservices_*.dump.enc")
MIB = 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_for(archive: Path) -> Path:
    return archive.with_name(archive.name + ".json")


def _read_manifest(archive: Path) -> tuple[dict | None, str | None]:
    path = _manifest_for(archive)
    if not path.exists():
        return None, "MANIFEST_MISSING"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        return None, "MANIFEST_UNSAFE"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "MANIFEST_INVALID"
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return None, "MANIFEST_UNSUPPORTED"
    if data.get("archive") != archive.name:
        return None, "MANIFEST_ARCHIVE_MISMATCH"
    if data.get("backend") not in {"sqlite", "postgresql"}:
        return None, "MANIFEST_BACKEND_INVALID"
    if not isinstance(data.get("sha256"), str) or len(data["sha256"]) != 64:
        return None, "MANIFEST_CHECKSUM_INVALID"
    if isinstance(data.get("size_bytes"), bool) or not isinstance(data.get("size_bytes"), int) or data["size_bytes"] < 0:
        return None, "MANIFEST_SIZE_INVALID"
    if any(ch not in "0123456789abcdefABCDEF" for ch in data["sha256"]):
        return None, "MANIFEST_CHECKSUM_INVALID"
    drill = data.get("restore_drill")
    if not isinstance(drill, dict) or drill.get("status") not in {
        "RESTORE_DRILL_PASSED", "RESTORE_DRILL_FAILED", "NOT_RUN"
    }:
        return None, "MANIFEST_RESTORE_DRILL_INVALID"
    return data, None


def _sqlite_check(path: Path) -> tuple[bool, str]:
    try:
        uri = path.as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as con:
            row = con.execute("PRAGMA quick_check(1)").fetchone()
            if not row or row[0] != "ok":
                return False, str(row[0] if row else "NO_RESULT")[:120]
        return True, "SQLITE_QUICK_CHECK_PASSED"
    except (sqlite3.Error, OSError, ValueError) as exc:
        return False, f"SQLITE_CHECK_FAILED: {type(exc).__name__}"


def _archive_check(path: Path, backend: str) -> tuple[bool, str]:
    try:
        if path.name.lower().endswith(".enc"):
            from scripts.backup_encryption import verify_encrypted_file, BackupEncryptionKeyError
            try:
                verify_encrypted_file(path)
                return True, "ENCRYPTED_AUTHENTICATION_PASSED"
            except BackupEncryptionKeyError:
                # The checksum can still be checked against the manifest, but
                # authenticated decryption cannot be confirmed without the key.
                return True, "ENCRYPTION_KEY_REQUIRED_FOR_AUTHENTICATION"
            except Exception as exc:
                return False, f"ENCRYPTED_AUTHENTICATION_FAILED: {type(exc).__name__}"
        if backend == "sqlite":
            return _sqlite_check(path)
        with path.open("rb") as stream:
            if stream.read(5) != b"PGDMP":
                return False, "POSTGRES_ARCHIVE_HEADER_INVALID"
        return True, "POSTGRES_CUSTOM_ARCHIVE_HEADER_OK"
    except OSError as exc:
        return False, f"ARCHIVE_READ_FAILED: {type(exc).__name__}"


class BackupMonitoringService:
    """Inventory and assess backup files without creating, deleting or restoring."""

    def __init__(
        self,
        directory: Path | str | None = None,
        *,
        max_age_hours: int | None = None,
        minimum_free_mb: int | None = None,
        verify_latest: int = 3,
    ):
        root = Path(__file__).resolve().parents[2]
        configured = directory if directory is not None else os.getenv("BANK_BACKUP_DIR", "backups")
        self.directory = Path(configured)
        if not self.directory.is_absolute():
            self.directory = root / self.directory
        self.max_age_hours = self._setting(max_age_hours, "BANK_BACKUP_MAX_AGE_HOURS", 26, 1, 8760)
        self.minimum_free_mb = self._setting(minimum_free_mb, "BANK_BACKUP_MIN_FREE_MB", 256, 0, 1024 * 1024)
        if isinstance(verify_latest, bool) or not isinstance(verify_latest, int) or not 1 <= verify_latest <= 50:
            raise ValueError("verify_latest must be between 1 and 50")
        self.verify_latest = verify_latest
        self.require_encryption = os.getenv("BANK_REQUIRE_ENCRYPTED_BACKUPS", "false").strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _setting(value: int | None, env_name: str, default: int, minimum: int, maximum: int) -> int:
        raw = value if value is not None else os.getenv(env_name, str(default))
        try:
            parsed = int(raw)
        except (TypeError, ValueError):
            parsed = default
        return min(maximum, max(minimum, parsed))

    def inspect(self) -> dict:
        now = datetime.now(timezone.utc).timestamp()
        directory_exists = self.directory.is_dir() and not self.directory.is_symlink()
        archives: list[Path] = []
        if directory_exists:
            for pattern in ARCHIVE_GLOBS:
                archives.extend(
                    p for p in self.directory.glob(pattern)
                    if p.is_file() and not p.is_symlink() and not p.name.endswith(".tmp")
                )
        archives.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)

        records = []
        alerts = []
        failed = stale = missing_manifest = restore_passed = restore_skipped = restore_failed = 0
        verified = 0
        total_bytes = 0
        for index, archive in enumerate(archives):
            try:
                stat = archive.stat()
                total_bytes += stat.st_size
                age_hours = max(0.0, (now - stat.st_mtime) / 3600)
                manifest, manifest_error = _read_manifest(archive)
                if archive.name.lower().endswith(".dump") or archive.name.lower().endswith(".dump.enc"):
                    backend = "postgresql"
                elif archive.name.lower().endswith(".sqlite3") or archive.name.lower().endswith(".sqlite3.enc"):
                    backend = "sqlite"
                else:
                    backend = (manifest or {}).get("backend", "unknown")
                is_recent_for_verify = index < self.verify_latest
                integrity = "NOT_RECHECKED"
                checksum = "NOT_RECHECKED"
                errors: list[str] = []

                if manifest_error == "MANIFEST_MISSING":
                    missing_manifest += 1
                    errors.append(manifest_error)
                elif manifest_error:
                    errors.append(manifest_error)
                if self.require_encryption and not archive.name.lower().endswith(".enc"):
                    errors.append("BACKUP_UNENCRYPTED")
                if manifest:
                    if manifest.get("backend") != backend:
                        errors.append("MANIFEST_BACKEND_MISMATCH")
                    if manifest.get("size_bytes") != stat.st_size:
                        errors.append("MANIFEST_SIZE_MISMATCH")
                    if manifest.get("backup_verification") != "PASSED":
                        errors.append("BACKUP_NOT_MARKED_VERIFIED")

                if is_recent_for_verify:
                    ok, integrity_detail = _archive_check(archive, backend)
                    integrity = ("KEY_REQUIRED" if integrity_detail == "ENCRYPTION_KEY_REQUIRED_FOR_AUTHENTICATION" else ("PASSED" if ok else "FAILED"))
                    if not ok:
                        errors.append(integrity_detail)
                    elif integrity == "KEY_REQUIRED":
                        errors.append(integrity_detail)
                    digest = _sha256(archive)
                    expected = (manifest or {}).get("sha256")
                    sidecar = archive.with_name(archive.name + ".sha256")
                    if (backend == "postgresql" or archive.name.lower().endswith(".enc")) and sidecar.is_file():
                        try:
                            expected_sidecar = sidecar.read_text(encoding="ascii").strip().split()[0].lower()
                        except (OSError, UnicodeError, IndexError):
                            expected_sidecar = ""
                        if len(expected_sidecar) == 64 and expected_sidecar == digest:
                            checksum = "PASSED"
                        else:
                            checksum = "FAILED"
                            errors.append("POSTGRES_CHECKSUM_MISMATCH")
                    elif expected:
                        if expected.lower() == digest:
                            checksum = "PASSED"
                        else:
                            checksum = "FAILED"
                            errors.append("MANIFEST_CHECKSUM_MISMATCH")
                    else:
                        checksum = "MISSING"
                    if integrity == "PASSED" and checksum in {"PASSED", "MISSING"} and not errors:
                        verified += 1
                elif manifest:
                    integrity = "PASSED_AT_CREATION" if manifest.get("backup_verification") == "PASSED" else "UNKNOWN"
                    checksum = "RECORDED_NOT_RECHECKED"

                drill = (manifest or {}).get("restore_drill") or {}
                drill_status = drill.get("status", "NOT_RECORDED") if isinstance(drill, dict) else "MANIFEST_INVALID"
                if drill_status == "RESTORE_DRILL_PASSED":
                    restore_passed += 1
                elif drill_status == "RESTORE_DRILL_FAILED":
                    restore_failed += 1
                    errors.append("RESTORE_DRILL_FAILED")
                else:
                    restore_skipped += 1
                    errors.append("RESTORE_DRILL_NOT_CONFIRMED")

                if age_hours > self.max_age_hours:
                    stale += 1
                    errors.append("BACKUP_STALE")
                integrity_failure = any("FAILED" in e or "MISMATCH" in e or "INVALID" in e or "UNSAFE" in e or e == "BACKUP_UNENCRYPTED" for e in errors)
                if integrity_failure:
                    failed += 1
                status = "FAILED" if integrity_failure else ("WARNING" if errors or age_hours > self.max_age_hours else "OK")
                created = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
                records.append({
                    "filename": archive.name,
                    "backend": backend,
                    "created_at": created,
                    "age_hours": round(age_hours, 1),
                    "size_bytes": stat.st_size,
                    "integrity_status": integrity,
                    "checksum_status": checksum,
                    "encryption_status": ((manifest or {}).get("encryption") or {}).get("status", "NOT_ENCRYPTED"),
                    "restore_drill_status": drill_status,
                    "restore_drill_reason": (drill.get("reason")[:120] if isinstance(drill, dict) and isinstance(drill.get("reason"), str) else None),
                    "status": status,
                    "issues": errors[:8],
                })
            except OSError as exc:
                failed += 1
                records.append({
                    "filename": archive.name,
                    "backend": "unknown",
                    "created_at": None,
                    "age_hours": None,
                    "size_bytes": None,
                    "integrity_status": "FAILED",
                    "checksum_status": "UNKNOWN",
                    "restore_drill_status": "UNKNOWN",
                    "status": "FAILED",
                    "issues": [f"ARCHIVE_STAT_FAILED: {type(exc).__name__}"],
                })

        disk = self._disk_report()
        if not records:
            alerts.append({"code": "NO_BACKUPS_FOUND", "severity": "CRITICAL", "message": "No recognized BankServices backup archives were found in the configured backup directory."})
        if failed:
            alerts.append({"code": "BACKUP_INTEGRITY_ISSUES", "severity": "CRITICAL", "message": f"{failed} backup archive(s) have a failed or inconsistent integrity record."})
        unencrypted = sum(1 for record in records if "BACKUP_UNENCRYPTED" in record.get("issues", []))
        if self.require_encryption and unencrypted:
            alerts.append({"code": "BACKUP_UNENCRYPTED", "severity": "CRITICAL", "message": f"{unencrypted} backup archive(s) are plaintext although encrypted backups are mandatory."})
        if stale:
            alerts.append({"code": "BACKUP_STALE", "severity": "WARNING", "message": f"{stale} backup archive(s) are older than the configured {self.max_age_hours}-hour freshness window."})
        if missing_manifest:
            alerts.append({"code": "BACKUP_MANIFEST_MISSING", "severity": "WARNING", "message": f"{missing_manifest} archive(s) predate the manifest feature or have no metadata manifest."})
        if disk and disk["free_bytes"] < self.minimum_free_mb * MIB:
            alerts.append({"code": "BACKUP_DISK_LOW", "severity": "CRITICAL", "message": "Free space on the backup volume is below the configured safety reserve."})
        if restore_failed:
            alerts.append({"code": "RESTORE_DRILL_FAILED", "severity": "CRITICAL", "message": f"The isolated restore drill failed for {restore_failed} backup(s); do not rely on those archives until investigated."})
        if restore_skipped:
            alerts.append({"code": "RESTORE_DRILL_NOT_CONFIRMED", "severity": "WARNING", "message": f"{restore_skipped} backup(s) have no confirmed restore-drill result."})
        if not directory_exists:
            alerts.append({"code": "BACKUP_DIRECTORY_UNAVAILABLE", "severity": "CRITICAL", "message": "The configured backup directory does not exist or is not a regular directory."})
        key_required = sum(1 for record in records if record.get("integrity_status") == "KEY_REQUIRED")
        if key_required:
            alerts.append({"code": "BACKUP_ENCRYPTION_KEY_REQUIRED", "severity": "WARNING", "message": f"{key_required} encrypted backup(s) could not be authenticated because BANK_BACKUP_ENCRYPTION_KEY is not configured."})

        severities = {a["severity"] for a in alerts}
        overall = "CRITICAL" if "CRITICAL" in severities else ("WARNING" if alerts else "UP")
        latest = records[0] if records else None
        return {
            "status": overall,
            "read_only": True,
            "directory_available": directory_exists,
            "directory_label": self.directory.name or "backups",
            "policy": {"max_age_hours": self.max_age_hours, "minimum_free_mb": self.minimum_free_mb, "recheck_latest_archives": self.verify_latest, "require_encryption": self.require_encryption},
            "metrics": {
                "backup_count": len(records),
                "verified_count": verified,
                "failed_count": failed,
                "stale_count": stale,
                "missing_manifest_count": missing_manifest,
                "restore_drill_passed_count": restore_passed,
                "restore_drill_failed_count": restore_failed,
                "restore_drill_not_confirmed_count": restore_skipped,
                "total_archive_bytes": total_bytes,
                "latest_age_hours": latest["age_hours"] if latest else None,
            },
            "disk": disk,
            "latest": latest,
            "alerts": alerts,
            "backups": records[:50],
        }

    def _disk_report(self) -> dict | None:
        candidate = self.directory
        while not candidate.exists() and candidate != candidate.parent:
            candidate = candidate.parent
        try:
            usage = shutil.disk_usage(candidate)
        except OSError:
            return None
        return {
            "free_bytes": int(usage.free),
            "total_bytes": int(usage.total),
            "free_percent": round((usage.free / usage.total) * 100, 1) if usage.total else 0,
            "minimum_free_mb": self.minimum_free_mb,
            "below_reserve": usage.free < self.minimum_free_mb * MIB,
        }
