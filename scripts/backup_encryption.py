"""Authenticated AES-256-GCM encryption for BankServices backup archives.

The 32-byte base64url key is supplied via BANK_BACKUP_ENCRYPTION_KEY. It is
never accepted as a command-line argument and must be stored separately from
backup files. Decryption is atomic: unauthenticated plaintext is never promoted
into the requested destination.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import secrets
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"BSBKENC1"  # 8 bytes: format + version
NONCE_BYTES = 12
TAG_BYTES = 16
KEY_BYTES = 32
CHUNK_BYTES = 1024 * 1024


class BackupEncryptionError(ValueError):
    """Invalid encrypted archive or failed authenticated decryption."""


class BackupEncryptionKeyError(RuntimeError):
    """Missing or invalid backup-encryption key."""


def backup_encryption_required() -> bool:
    return os.getenv("BANK_REQUIRE_ENCRYPTED_BACKUPS", "false").strip().lower() in {"1", "true", "yes", "on"}


def enforce_backup_encryption_policy(encrypt: bool) -> None:
    """Fail before backup creation when cloud policy requires authenticated encryption."""
    if backup_encryption_required() and not encrypt:
        raise BackupEncryptionKeyError(
            "Encrypted backups are mandatory by BANK_REQUIRE_ENCRYPTED_BACKUPS; enable BANK_BACKUP_ENCRYPTION_ENABLED."
        )
    if backup_encryption_required():
        get_key()


def generate_key() -> str:
    """Return a new high-entropy, base64url-encoded AES-256 key."""
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii").rstrip("=")


def get_key(value: str | None = None) -> bytes:
    raw = value if value is not None else os.getenv("BANK_BACKUP_ENCRYPTION_KEY", "").strip()
    if not raw and value is None:
        key_file = os.getenv("BANK_BACKUP_ENCRYPTION_KEY_FILE", "").strip()
        if key_file:
            path = Path(key_file).expanduser()
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
                raise BackupEncryptionKeyError("Configured backup key file is missing, unsafe or too large")
            if os.name != "nt" and path.stat().st_mode & 0o077:
                raise BackupEncryptionKeyError("Backup key file permissions must be owner-only (chmod 600)")
            try:
                raw = path.read_text(encoding="ascii").strip()
            except (OSError, UnicodeError) as exc:
                raise BackupEncryptionKeyError("Could not read the configured backup key file") from exc
    if not raw:
        raise BackupEncryptionKeyError(
            "Set BANK_BACKUP_ENCRYPTION_KEY or BANK_BACKUP_ENCRYPTION_KEY_FILE; keep the key separate from the backup volume"
        )
    try:
        encoded = raw.encode("ascii")
        decoded = base64.b64decode(encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError) as exc:
        raise BackupEncryptionKeyError("Backup encryption key must be base64url-encoded") from exc
    if len(decoded) != KEY_BYTES:
        raise BackupEncryptionKeyError("Backup encryption key must decode to exactly 32 bytes")
    return decoded


def is_encrypted_backup(path: Path | str) -> bool:
    return str(path).lower().endswith(".enc")


def _safe_regular_file(path: Path, label: str) -> Path:
    path = Path(path).expanduser()
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f"{label} must be an existing regular file, not a symlink")
    return path.resolve()


def _new_temp(destination: Path) -> Path:
    return destination.with_name(destination.name + f".{uuid.uuid4().hex}.tmp")


def _fsync_and_restrict(path: Path) -> None:
    if os.name != "nt":
        path.chmod(0o600)
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def _write_digest_sidecar(path: Path) -> Path:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    sidecar = path.with_name(path.name + ".sha256")
    if sidecar.exists() or sidecar.is_symlink():
        raise FileExistsError(f"Refusing to overwrite checksum sidecar: {sidecar.name}")
    temporary = _new_temp(sidecar)
    try:
        with temporary.open("x", encoding="ascii", newline="\n") as stream:
            stream.write(f"{digest.hexdigest()}  {path.name}\n")
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            temporary.chmod(0o600)
        os.replace(temporary, sidecar)
    finally:
        temporary.unlink(missing_ok=True)
    return sidecar


def encrypt_file(source: Path | str, destination: Path | str, key: bytes | None = None) -> Path:
    """Encrypt a file to an authenticated .enc container without overwriting."""
    source = _safe_regular_file(Path(source), "Backup source")
    destination = Path(destination).expanduser().absolute()
    if source == destination:
        raise ValueError("Encrypted backup destination must differ from source")
    if not destination.name.lower().endswith(".enc"):
        raise ValueError("Encrypted backup destination must end with .enc")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Refusing to overwrite encrypted backup: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    secret = key if key is not None else get_key()
    if len(secret) != KEY_BYTES:
        raise BackupEncryptionKeyError("AES-256 key must contain exactly 32 bytes")
    nonce = secrets.token_bytes(NONCE_BYTES)
    header = MAGIC + nonce
    encryptor = Cipher(algorithms.AES(secret), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)
    temporary = _new_temp(destination)
    try:
        output_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with source.open("rb") as input_stream, os.fdopen(output_fd, "wb") as output_stream:
            output_stream.write(header)
            for chunk in iter(lambda: input_stream.read(CHUNK_BYTES), b""):
                encrypted = encryptor.update(chunk)
                if encrypted:
                    output_stream.write(encrypted)
            final = encryptor.finalize()
            if final:
                output_stream.write(final)
            output_stream.write(encryptor.tag)
            output_stream.flush()
            os.fsync(output_stream.fileno())
        _fsync_and_restrict(temporary)
        os.replace(temporary, destination)
        try:
            _write_digest_sidecar(destination)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return destination
    finally:
        temporary.unlink(missing_ok=True)


def _decrypt_stream(source: Path, output_stream, key: bytes) -> None:
    size = source.stat().st_size
    minimum = len(MAGIC) + NONCE_BYTES + TAG_BYTES
    if size < minimum:
        raise BackupEncryptionError("Encrypted backup is truncated")
    with source.open("rb") as stream:
        header = stream.read(len(MAGIC) + NONCE_BYTES)
        if len(header) != len(MAGIC) + NONCE_BYTES or header[:len(MAGIC)] != MAGIC:
            raise BackupEncryptionError("Encrypted backup header or version is invalid")
        nonce = header[len(MAGIC):]
        ciphertext_remaining = size - len(header) - TAG_BYTES
        stream.seek(size - TAG_BYTES)
        tag = stream.read(TAG_BYTES)
        if len(tag) != TAG_BYTES:
            raise BackupEncryptionError("Encrypted backup authentication tag is missing")
        stream.seek(len(header))
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header)
        remaining = ciphertext_remaining
        while remaining:
            chunk = stream.read(min(CHUNK_BYTES, remaining))
            if not chunk:
                raise BackupEncryptionError("Encrypted backup ciphertext is truncated")
            remaining -= len(chunk)
            plaintext = decryptor.update(chunk)
            if plaintext:
                output_stream.write(plaintext)
        try:
            final = decryptor.finalize()
        except InvalidTag as exc:
            raise BackupEncryptionError("Backup authentication failed: wrong key or archive modified") from exc
        if final:
            output_stream.write(final)


def verify_encrypted_file(source: Path | str, key: bytes | None = None) -> dict[str, int | str]:
    """Authenticate the complete archive without writing plaintext to disk."""
    source = _safe_regular_file(Path(source), "Encrypted backup")
    secret = key if key is not None else get_key()
    if len(secret) != KEY_BYTES:
        raise BackupEncryptionKeyError("AES-256 key must contain exactly 32 bytes")
    sidecar = source.with_name(source.name + ".sha256")
    if sidecar.is_file() and not sidecar.is_symlink():
        expected = sidecar.read_text(encoding="ascii").strip().split()[0].lower()
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
                digest.update(chunk)
        if len(expected) != 64 or digest.hexdigest() != expected:
            raise BackupEncryptionError("Encrypted backup SHA-256 sidecar mismatch")
    class NullWriter:
        def write(self, value: bytes) -> int:
            return len(value)
    _decrypt_stream(source, NullWriter(), secret)
    return {"status": "AUTHENTICATED", "size_bytes": source.stat().st_size}


def decrypt_file(source: Path | str, destination: Path | str, key: bytes | None = None) -> Path:
    """Decrypt only after GCM authentication; promote output atomically."""
    source = _safe_regular_file(Path(source), "Encrypted backup")
    destination = Path(destination).expanduser().absolute()
    if source == destination:
        raise ValueError("Decrypted backup destination must differ from source")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Refusing to overwrite decrypted backup: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    secret = key if key is not None else get_key()
    if len(secret) != KEY_BYTES:
        raise BackupEncryptionKeyError("AES-256 key must contain exactly 32 bytes")
    temporary = _new_temp(destination)
    try:
        output_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(output_fd, "wb") as output_stream:
            _decrypt_stream(source, output_stream, secret)
            output_stream.flush()
            os.fsync(output_stream.fileno())
        _fsync_and_restrict(temporary)
        os.replace(temporary, destination)
        return destination
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def temporary_decrypted_archive(source: Path | str, key: bytes | None = None):
    """Yield original archive or a private temporary plaintext copy for restore."""
    raw_source = Path(source).expanduser()
    if raw_source.is_symlink():
        raise FileNotFoundError("Backup archive must not be a symbolic link")
    source = raw_source.resolve()
    if not is_encrypted_backup(source):
        yield source
        return
    suffix = ".dump" if source.name.lower().endswith(".dump.enc") else ".sqlite3"
    with tempfile.TemporaryDirectory(prefix="bankservices-restore-") as folder:
        if os.name != "nt":
            Path(folder).chmod(0o700)
        destination = Path(folder) / ("decrypted_backup" + suffix)
        decrypt_file(source, destination, key)
        yield destination


def main() -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate-key", help="Generate a new 256-bit key; save it in a separate secret store")
    sub.add_parser("check-policy", help="Validate the required encrypted-backup policy and key before backup")
    encrypt_parser = sub.add_parser("encrypt", help="Encrypt a database backup archive")
    encrypt_parser.add_argument("source", type=Path)
    encrypt_parser.add_argument("destination", type=Path)
    decrypt_parser = sub.add_parser("decrypt", help="Decrypt an archive after GCM authentication")
    decrypt_parser.add_argument("source", type=Path)
    decrypt_parser.add_argument("destination", type=Path)
    verify_parser = sub.add_parser("verify", help="Authenticate encrypted backup without writing plaintext")
    verify_parser.add_argument("source", type=Path)
    args = parser.parse_args()
    if args.command == "generate-key":
        print(generate_key())
        print("Store this key outside the application folder and backup volume. It cannot be recovered if lost.")
        return 0
    if args.command == "check-policy":
        enabled = os.getenv("BANK_BACKUP_ENCRYPTION_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
        enforce_backup_encryption_policy(enabled)
        print("Encrypted backup policy: OK")
    elif args.command == "encrypt":
        print(f"Encrypted backup: {encrypt_file(args.source, args.destination)}")
    elif args.command == "decrypt":
        print(f"Authenticated decrypted backup: {decrypt_file(args.source, args.destination)}")
    elif args.command == "verify":
        print(verify_encrypted_file(args.source))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
