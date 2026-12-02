"""Safe PostgreSQL custom-format backup and restore helpers.

Credentials are passed to libpq through environment variables, never command
line arguments. Only trusted backup archives should be restored.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

from backup_encryption import (
    is_encrypted_backup, temporary_decrypted_archive, encrypt_file, verify_encrypted_file,
)


_QUERY_ENV = {
    "sslmode": "PGSSLMODE",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcrl": "PGSSLCRL",
    "gssencmode": "PGGSSENCMODE",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
    "channel_binding": "PGCHANNELBINDING",
    "application_name": "PGAPPNAME",
    "options": "PGOPTIONS",
}


def postgres_connection_config(connection_url: str) -> tuple[list[str], dict[str, str], str]:
    """Return safe libpq CLI arguments, environment and database name."""
    parsed = urlparse(connection_url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError("DATABASE_URL must use postgresql:// or postgres://")
    database = unquote(parsed.path.lstrip("/"))
    if not database:
        raise ValueError("DATABASE_URL must include a database name")

    args: list[str] = []
    env = os.environ.copy()
    env.pop("PGPASSWORD", None)
    if parsed.hostname:
        args.extend(["--host", parsed.hostname])
    if parsed.port:
        args.extend(["--port", str(parsed.port)])
    if parsed.username:
        args.extend(["--username", unquote(parsed.username)])
    if parsed.password is not None:
        env["PGPASSWORD"] = unquote(parsed.password)

    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        env_name = _QUERY_ENV.get(key)
        if env_name:
            env[env_name] = value
        elif key == "connect_timeout":
            # pg_dump/pg_restore do not expose this as a CLI switch. libpq
            # reads PGCONNECT_TIMEOUT from the environment.
            env["PGCONNECT_TIMEOUT"] = value
        else:
            raise ValueError(f"Unsupported PostgreSQL URL parameter: {key}")

    # Do not leak the credential via PG* inherited from the shell when the URL
    # intentionally omits a password; libpq may still use .pgpass if present.
    return args, env, database


def _run_tool(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, env=env, text=True, capture_output=True, check=True)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required PostgreSQL utility not found: {command[0]}. Install PostgreSQL client tools and add them to PATH.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        # Never include a URL or password in the surfaced error.
        raise RuntimeError(f"{command[0]} failed: {detail[:1200]}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _checksum_path(archive: Path) -> Path:
    return archive.with_name(archive.name + ".sha256")


def validate_postgres_backup(archive: Path, pg_restore_bin: str = "pg_restore") -> None:
    if is_encrypted_backup(archive):
        with temporary_decrypted_archive(archive) as decrypted:
            return validate_postgres_backup(decrypted, pg_restore_bin)
    archive = archive.resolve()
    if not archive.is_file() or archive.stat().st_size < 5:
        raise FileNotFoundError(f"PostgreSQL backup archive not found or too small: {archive}")
    with archive.open("rb") as stream:
        if stream.read(5) != b"PGDMP":
            raise ValueError("File is not a PostgreSQL custom-format dump (PGDMP header missing)")
    checksum_file = _checksum_path(archive)
    if checksum_file.exists():
        expected = checksum_file.read_text(encoding="ascii").strip().split()[0]
        if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected.lower()):
            raise ValueError("Backup checksum file is malformed")
        if _sha256(archive) != expected.lower():
            raise ValueError("PostgreSQL backup checksum mismatch; archive may be damaged or modified")
    _run_tool([pg_restore_bin, "--list", str(archive)], os.environ.copy())


def backup_postgres_database(
    connection_url: str,
    destination: Path,
    pg_dump_bin: str = "pg_dump",
) -> Path:
    destination = destination.resolve()
    checksum_file = _checksum_path(destination)
    if destination.exists() or checksum_file.exists():
        raise FileExistsError(f"Refusing to overwrite existing PostgreSQL backup: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    conn_args, env, database = postgres_connection_config(connection_url)
    temporary = destination.with_name(destination.name + f".{uuid.uuid4().hex}.tmp")
    command = [pg_dump_bin, "--format=custom", "--compress=6", "--no-owner", "--no-acl", "--file", str(temporary), *conn_args, "--dbname", database]
    try:
        _run_tool(command, env)
        if not temporary.is_file() or temporary.stat().st_size < 5:
            raise RuntimeError("pg_dump completed but did not create a valid archive")
        with temporary.open("rb") as stream:
            if stream.read(5) != b"PGDMP":
                raise RuntimeError("pg_dump output is not a custom-format PostgreSQL archive")
        os.replace(temporary, destination)
        if os.name != "nt":
            destination.chmod(0o600)
        digest = _sha256(destination)
        checksum_tmp = checksum_file.with_name(checksum_file.name + f".{uuid.uuid4().hex}.tmp")
        try:
            checksum_tmp.write_text(f"{digest}  {destination.name}\n", encoding="ascii")
            if os.name != "nt":
                checksum_tmp.chmod(0o600)
            os.replace(checksum_tmp, checksum_file)
        finally:
            checksum_tmp.unlink(missing_ok=True)
        return destination
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        checksum_file.unlink(missing_ok=True)
        raise


def restore_postgres_database(
    archive: Path,
    connection_url: str,
    confirmation: bool = False,
    pg_dump_bin: str = "pg_dump",
    pg_restore_bin: str = "pg_restore",
) -> Path:
    original_archive = Path(archive).expanduser()
    if original_archive.is_symlink():
        raise FileNotFoundError("PostgreSQL backup archive must not be a symbolic link")
    original_archive = original_archive.resolve()
    encrypted_input = is_encrypted_backup(original_archive)
    if not confirmation:
        raise PermissionError("PostgreSQL restore is destructive; pass --confirm-replace explicitly")

    # Decrypted contents live only in a private temporary directory. The
    # pre-restore safety snapshot remains beside the encrypted source archive.
    with temporary_decrypted_archive(original_archive) as plain_archive:
        validate_postgres_backup(plain_archive, pg_restore_bin)
        conn_args, env, database = postgres_connection_config(connection_url)

        if encrypted_input:
            plain_safety = original_archive.with_name(
                original_archive.name[:-len(".enc")].rsplit(".", 1)[0] + "_before_restore.dump"
            )
            safety = Path(str(plain_safety) + ".enc")
            backup_postgres_database(connection_url, plain_safety, pg_dump_bin)
            try:
                encrypt_file(plain_safety, safety)
                verify_encrypted_file(safety)
            except Exception:
                # Preserve the unencrypted safety dump if encryption fails;
                # never proceed with destructive restore without a safety copy.
                raise
            plain_safety.unlink(missing_ok=True)
            Path(str(plain_safety) + ".sha256").unlink(missing_ok=True)
        else:
            safety = original_archive.with_name(original_archive.stem + "_before_restore" + original_archive.suffix)
            backup_postgres_database(connection_url, safety, pg_dump_bin)

        command = [
            pg_restore_bin,
            "--clean", "--if-exists", "--no-owner", "--no-acl",
            "--exit-on-error", "--single-transaction",
            *conn_args, "--dbname", database, str(plain_archive),
        ]
        try:
            _run_tool(command, env)
        except Exception as exc:
            raise RuntimeError(
                "PostgreSQL restore failed; pg_restore was run in a single transaction. "
                f"The safety archive was preserved at: {safety}. Details: {exc}"
            ) from exc

        # A restored archive may contain still-valid persisted bearer sessions.
        # Revoke them immediately so old tokens cannot be reused after rollback.
        try:
            import psycopg
            with psycopg.connect(connection_url, connect_timeout=10) as con:
                table = con.execute("SELECT to_regclass('public.auth_sessions')").fetchone()
                if table and table[0] is not None:
                    con.execute(
                        "UPDATE auth_sessions SET revoked_at = CURRENT_TIMESTAMP::text WHERE revoked_at IS NULL"
                    )
        except Exception as exc:
            raise RuntimeError(
                "Database restore completed, but revoking restored sessions could not be confirmed. "
                "Keep the application stopped and inspect auth_sessions before reopening it."
            ) from exc
    return safety
