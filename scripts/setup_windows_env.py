"""Prepare a safe first-run .env file for Windows launchers.

Only placeholder/missing secrets are generated. Existing valid secrets are never rotated.
Generated first-admin credentials are written to FIRST_LOGIN.txt on first setup.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import socket
import subprocess
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
FIRST_LOGIN_FILE = ROOT / "FIRST_LOGIN.txt"


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def set_env_value(text: str, key: str, value: str) -> str:
    lines = text.splitlines()
    pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
    for index, line in enumerate(lines):
        if pattern.match(line):
            lines[index] = f"{key}={value}"
            return "\n".join(lines) + "\n"
    if lines and lines[-1].strip():
        lines.append("")
    lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"



def remove_env_value(text: str, key: str) -> tuple[str, bool]:
    """Remove a retired configuration key without disturbing unrelated settings."""
    pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=", re.I)
    lines = text.splitlines()
    kept = [line for line in lines if not pattern.match(line)]
    removed = len(kept) != len(lines)
    return ("\n".join(kept) + ("\n" if kept else ""), removed)

def is_placeholder(value: str | None) -> bool:
    if not value:
        return True
    lowered = value.strip().lower()
    return any(marker in lowered for marker in ("replace", "change-this", "change_this", "your-secret", "your-password", "demoonly", "bankdemo2026"))


def update_database_url(raw_url: str, password: str, host_port: int | None = None) -> str:
    """Synchronize the host-side URL password and published PostgreSQL port."""
    if not raw_url or raw_url.startswith("sqlite:"):
        return raw_url
    parts = urlsplit(raw_url)
    if parts.scheme not in {"postgres", "postgresql"}:
        return raw_url
    username = parts.username or "bankservices"
    host = parts.hostname or "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    selected_port = host_port or parts.port or 5432
    port = f":{selected_port}"
    netloc = f"{quote(username, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/bankservices", parts.query, parts.fragment))



def is_port_available(port: int, host: str = "127.0.0.1") -> bool:
    """Return whether a TCP port can be bound on the local host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def port_is_published_by_compose_project(port: int, project_name: str | None = None) -> bool:
    """Return true only when a running container in this Compose project publishes port."""
    project = project_name or "bankservices-v113"
    try:
        result = subprocess.run(
            ["docker", "ps", "--filter", f"label=com.docker.compose.project={project}", "--format", "{{.Ports}}"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    pattern = re.compile(rf"(?:127\.0\.0\.1:|0\.0\.0\.0:|\[::\]:|:::)?{port}->")
    return any(pattern.search(line) for line in result.stdout.splitlines())


def choose_available_port(
    raw_value: str | None,
    setting_name: str,
    default: int,
    messages: list[str],
    already_reserved: bool = False,
    project_name: str | None = None,
) -> int:
    """Keep a configured port when free, otherwise choose the next free port safely.

    Once a port has been selected and persisted, do not treat the running service
    itself as an external conflict on later launches.
    """
    try:
        preferred = int(raw_value or default)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"{setting_name} must be a valid TCP port number.") from exc
    if not 1024 <= preferred <= 65535:
        raise RuntimeError(f"{setting_name} must be between 1024 and 65535.")
    if already_reserved:
        # A locked port is stable only while it is actually published by this
        # Compose project. If another application has claimed it since the
        # previous run, move safely instead of failing at `docker compose up`.
        if is_port_available(preferred) or port_is_published_by_compose_project(preferred, project_name):
            return preferred
        messages.append(
            f"{setting_name} previously selected port {preferred} is now occupied by another process; selecting a new port."
        )
    elif is_port_available(preferred):
        return preferred
    for candidate in range(preferred + 1, min(preferred + 101, 65536)):
        if is_port_available(candidate):
            messages.append(f"{setting_name} port {preferred} is already in use; selected {candidate} instead.")
            return candidate
    raise RuntimeError(
        f"No free TCP port found for {setting_name} near {preferred}. "
        "Stop the conflicting service or choose another port in .env."
    )


def existing_bankservices_postgres_volumes() -> list[str]:
    """Find persistent BankServices PostgreSQL volumes without changing them."""
    try:
        result = subprocess.run(
            ["docker", "volume", "ls", "--format", "{{.Name}}"],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(
            "Could not verify existing Docker volumes because the Docker CLI is unavailable or timed out. "
            "No new .env or database credentials will be generated until the volume check succeeds."
        ) from exc
    if result.returncode != 0:
        raise RuntimeError(
            "Docker volume inspection failed. No new .env or database credentials will be generated; "
            "start Docker Desktop and retry after the volume listing succeeds."
        )
    return sorted(
        name.strip() for name in result.stdout.splitlines()
        if name.strip().endswith("_bankservices_pgdata")
    )

def _docker_service_env(project_name: str, service_name: str) -> dict[str, str]:
    """Read environment values from the newest existing Compose service container.

    Docker inspect exposes the container's configured environment to the local
    administrator. Values are consumed in memory and are never printed.
    """
    try:
        listing = subprocess.run(
            [
                "docker", "ps", "-aq",
                "--filter", f"label=com.docker.compose.project={project_name}",
                "--filter", f"label=com.docker.compose.service={service_name}",
            ],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Could not inspect existing Docker service containers for safe configuration recovery.") from exc
    if listing.returncode != 0:
        raise RuntimeError("Docker could not list existing Compose containers; no configuration was generated.")

    container_ids = [line.strip() for line in listing.stdout.splitlines() if line.strip()]
    for container_id in container_ids:
        try:
            inspected = subprocess.run(
                ["docker", "inspect", "--format", "{{range .Config.Env}}{{println .}}{{end}}", container_id],
                capture_output=True, text=True, timeout=8, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Could not inspect an existing Docker container; no configuration was generated.") from exc
        if inspected.returncode != 0:
            continue
        parsed = parse_env(inspected.stdout)
        if parsed:
            return parsed
    return {}


def recover_existing_volume_configuration(volumes: list[str], template_text: str) -> dict[str, str]:
    """Recover critical app/DB secrets from containers attached to an existing volume.

    A fresh secret cannot safely replace BANKSERVICES_SECRET or the backup key
    when an existing database may contain encrypted cards or encrypted backups.
    Fail closed when these original values are unavailable.
    """
    projects = sorted({name[: -len("_bankservices_pgdata")] for name in volumes})
    if len(projects) != 1:
        raise RuntimeError(
            "Multiple existing BankServices PostgreSQL volumes were found. Refusing to guess which database to attach; "
            "restore the matching previous .env file or isolate the intended Docker project first."
        )
    project_name = projects[0]
    postgres_env = _docker_service_env(project_name, "postgres")
    app_env = _docker_service_env(project_name, "bankservices")

    template_keys = set(parse_env(template_text))
    recovered = {key: value for key, value in app_env.items() if key in template_keys and value != ""}

    # The backend's DATABASE_URL reflects the credential it was configured to
    # use most recently. POSTGRES_PASSWORD in a long-lived postgres container's
    # Config.Env may be older because PostgreSQL role passwords can be rotated
    # independently of the container's original initialization environment.
    database_url = app_env.get("DATABASE_URL", "")
    database_password = ""
    try:
        parts = urlsplit(database_url)
        if parts.scheme in {"postgres", "postgresql"} and parts.password:
            database_password = unquote(parts.password)
    except ValueError:
        database_password = ""
    postgres_password = database_password or postgres_env.get("POSTGRES_PASSWORD", "")
    if postgres_password:
        recovered["POSTGRES_PASSWORD"] = postgres_password
    recovered["COMPOSE_PROJECT_NAME"] = project_name

    required = ("BANKSERVICES_SECRET", "BANK_BACKUP_ENCRYPTION_KEY", "POSTGRES_PASSWORD")
    missing = [name for name in required if not recovered.get(name) or is_placeholder(recovered.get(name))]
    if missing:
        raise RuntimeError(
            "An existing BankServices PostgreSQL volume was found, but the previous service containers do not expose "
            f"all required recovery secrets ({', '.join(missing)}). For data safety, no replacement keys or new .env "
            "were generated. Restore the original .env from the previous installation or restore these exact secrets "
            "from your secure secret store, then place that .env beside run_windows.bat. Do not delete the volume."
        )

    return recovered


def prepare_env(mode: str) -> tuple[str, list[str], str | None]:
    messages: list[str] = []
    if not ENV_FILE.exists():
        example = ROOT / ".env.example"
        if not example.exists():
            raise RuntimeError(".env.example is missing. Restore the project configuration files.")
        text = example.read_text(encoding="utf-8-sig")
        if mode == "postgres":
            existing_volumes = existing_bankservices_postgres_volumes()
            if existing_volumes:
                recovered = recover_existing_volume_configuration(existing_volumes, text)
                for key, value in recovered.items():
                    text = set_env_value(text, key, value)
                messages.append(
                    "Recovered the existing Compose project and its database/application encryption secrets from the "
                    "previous Docker containers. Existing PostgreSQL data will be preserved."
                )
    else:
        text = ENV_FILE.read_text(encoding="utf-8-sig")
    text, removed_legacy_identity_config = remove_env_value(text, "GOOGLE_CLIENT_ID")
    if removed_legacy_identity_config:
        messages.append("Removed a retired sign-in setting from the local .env file.")
    retired_device_keys = ("BANK_EXPO_PUSH_ENABLED", "EXPO_ACCESS_TOKEN", "BANK_PUSH_POLL_SECONDS", "BANK_EXPO_PUSH_URL", "EXPO_PUBLIC_EAS_PROJECT_ID")
    removed_device_settings = False
    for key in retired_device_keys:
        text, removed = remove_env_value(text, key)
        removed_device_settings = removed_device_settings or removed
    if removed_device_settings:
        messages.append("Removed obsolete native-app delivery settings from the local .env file.")
    values = parse_env(text)
    generated_admin_password: str | None = None

    secret = values.get("BANKSERVICES_SECRET")
    if is_placeholder(secret):
        secret = secrets.token_urlsafe(48)
        text = set_env_value(text, "BANKSERVICES_SECRET", secret)
        messages.append("Generated a new BANKSERVICES_SECRET (kept locally in .env).")
    else:
        from app.security.configuration import load_signing_secret
        try:
            load_signing_secret(secret)
        except RuntimeError as exc:
            raise RuntimeError(f"BANKSERVICES_SECRET is invalid. Set a new unique random value in .env; it was not overwritten. ({exc})") from exc

    backup_key = values.get("BANK_BACKUP_ENCRYPTION_KEY")
    if is_placeholder(backup_key):
        backup_dir = Path(values.get("BANK_BACKUP_DIR") or "backups")
        if not backup_dir.is_absolute():
            backup_dir = ROOT / backup_dir
        if backup_dir.exists() and any(backup_dir.rglob("*.enc")):
            raise RuntimeError(
                "Encrypted backup archives exist but BANK_BACKUP_ENCRYPTION_KEY is missing. "
                "The setup will not generate a replacement key because that would make existing backups unrecoverable. "
                "Restore the original backup key from the owner's secret store first."
            )
        backup_key = secrets.token_urlsafe(32)
        text = set_env_value(text, "BANK_BACKUP_ENCRYPTION_KEY", backup_key)
        messages.append("Generated a backup-encryption key (stored locally in .env; keep a separate offline copy).")
    else:
        import base64
        try:
            decoded_key = base64.urlsafe_b64decode(backup_key + "=" * (-len(backup_key) % 4))
        except Exception as exc:
            raise RuntimeError("BANK_BACKUP_ENCRYPTION_KEY is not a valid base64url key; the existing value was not changed.") from exc
        if len(decoded_key) != 32:
            raise RuntimeError("BANK_BACKUP_ENCRYPTION_KEY must decode to 32 bytes; the existing value was not changed.")

    postgres_password = values.get("POSTGRES_PASSWORD")
    if mode == "local":
        # The direct Python launcher uses the configured host port too. Re-check it
        # at every launch because another local service may have claimed it since
        # the previous run; unlike Docker, this process cannot reuse its own port.
        app_host_port = choose_available_port(
            values.get("BANKSERVICES_HOST_PORT"),
            "BANKSERVICES_HOST_PORT",
            8000,
            messages,
            already_reserved=False,
        )
        text = set_env_value(text, "BANKSERVICES_HOST_PORT", str(app_host_port))
        text = set_env_value(text, "BANKSERVICES_HOST_PORT_LOCKED", "false")

        # The template points at a PostgreSQL password that is intentionally not usable.
        # The direct Python launcher is a lightweight local-development path; use the
        # Docker launcher for the recommended PostgreSQL deployment.
        db_url = values.get("DATABASE_URL", "")
        if db_url.startswith(("postgres://", "postgresql://")) and is_placeholder(urlsplit(db_url).password):
            text = set_env_value(text, "DATABASE_URL", "")
            messages.append("The template PostgreSQL URL was not configured; local launcher will use SQLite. Use run_windows.bat for Docker-managed PostgreSQL.")

    if mode == "postgres":
        if is_placeholder(postgres_password):
            postgres_password = secrets.token_hex(24)
            text = set_env_value(text, "POSTGRES_PASSWORD", postgres_password)
            messages.append("Generated a new PostgreSQL password.")
        elif len(postgres_password) < 20 or not re.fullmatch(r"[A-Za-z0-9_-]+", postgres_password):
            raise RuntimeError(
                "POSTGRES_PASSWORD must be at least 20 characters and use only letters, digits, '_' or '-'. "
                "This avoids URL parsing problems in Docker Compose; the existing value was not overwritten."
            )

        compose_project = values.get("COMPOSE_PROJECT_NAME") or "bankservices-v113"
        postgres_host_port = choose_available_port(
            values.get("POSTGRES_HOST_PORT"),
            "POSTGRES_HOST_PORT",
            5432,
            messages,
            already_reserved=values.get("POSTGRES_HOST_PORT_LOCKED", "").lower() == "true",
            project_name=compose_project,
        )
        app_host_port = choose_available_port(
            values.get("BANKSERVICES_HOST_PORT"),
            "BANKSERVICES_HOST_PORT",
            8000,
            messages,
            already_reserved=values.get("BANKSERVICES_HOST_PORT_LOCKED", "").lower() == "true",
            project_name=compose_project,
        )
        text = set_env_value(text, "POSTGRES_HOST_PORT", str(postgres_host_port))
        text = set_env_value(text, "BANKSERVICES_HOST_PORT", str(app_host_port))
        # Persist selected ports so a running BankServices container is not mistaken
        # for an unrelated process on every subsequent launcher run.
        text = set_env_value(text, "POSTGRES_HOST_PORT_LOCKED", "true")
        text = set_env_value(text, "BANKSERVICES_HOST_PORT_LOCKED", "true")

        db_url = values.get("DATABASE_URL", "")
        if not db_url or db_url.startswith("sqlite:"):
            db_url = f"postgresql://bankservices:placeholder@127.0.0.1:{postgres_host_port}/bankservices"
        db_url = update_database_url(db_url, postgres_password, postgres_host_port)
        text = set_env_value(text, "DATABASE_URL", db_url)

    # Both local SQLite and PostgreSQL installations bootstrap a unique ADMIN.
    # Legacy SQLite demo users remain disabled; PostgreSQL demo data has a separate random-password flow below.
    username = values.get("BANK_BOOTSTRAP_ADMIN_USERNAME") or "bankadmin"
    if is_placeholder(username):
        username = "bankadmin"
        text = set_env_value(text, "BANK_BOOTSTRAP_ADMIN_USERNAME", username)
    admin_password = values.get("BANK_BOOTSTRAP_ADMIN_PASSWORD")
    if is_placeholder(admin_password):
        generated_admin_password = secrets.token_urlsafe(24)
        text = set_env_value(text, "BANK_BOOTSTRAP_ADMIN_PASSWORD", generated_admin_password)
        messages.append("Generated the first ADMIN password.")
    elif len(admin_password) < 16:
        raise RuntimeError(
            "BANK_BOOTSTRAP_ADMIN_PASSWORD must be at least 16 characters. "
            "The existing value was not overwritten."
        )

    demo_users = values.get("BANK_ALLOW_DEMO_USERS", "false").strip().lower()
    if demo_users not in {"true", "false"}:
        raise RuntimeError("BANK_ALLOW_DEMO_USERS must be either true or false.")
    if "BANK_ALLOW_DEMO_USERS" not in values:
        text = set_env_value(text, "BANK_ALLOW_DEMO_USERS", "false")

    # Demo data is always an explicit, separate action (run_demo_data.bat).
    # Force the legacy auto-seed flag off so old .env files cannot seed at startup.
    legacy_demo_setting = values.get("BANK_LOAD_DEMO_DATA", "false").strip().lower()
    if legacy_demo_setting not in {"true", "false"}:
        raise RuntimeError("BANK_LOAD_DEMO_DATA must be either true or false.")
    if legacy_demo_setting != "false":
        text = set_env_value(text, "BANK_LOAD_DEMO_DATA", "false")
        messages.append("Disabled automatic demo seeding; use run_demo_data.bat when you want demo records.")
    elif "BANK_LOAD_DEMO_DATA" not in values:
        text = set_env_value(text, "BANK_LOAD_DEMO_DATA", "false")

    ENV_FILE.write_text(text, encoding="utf-8", newline="\n")

    if generated_admin_password:
        FIRST_LOGIN_FILE.write_text(
            "BankServices first administrator credentials\n"
            "=============================================\n\n"
            f"Username: {username}\n"
            f"Password: {generated_admin_password}\n\n"
            "Store these credentials securely. Sign in through the Admin portal, change the password,\n"
            "and delete this file afterwards. This password is only used when the first admin is seeded;\n"
            "changing it in .env later does not reset an already-created admin account.\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            FIRST_LOGIN_FILE.chmod(0o600)
        messages.append("Saved the first ADMIN credentials to FIRST_LOGIN.txt. Keep this file private.")


    return text, messages, generated_admin_password


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare BankServices first-run environment on Windows.")
    parser.add_argument("--mode", choices=("postgres", "local"), default="postgres")
    args = parser.parse_args()
    try:
        _text, messages, _password = prepare_env(args.mode)
    except (OSError, RuntimeError) as exc:
        print(f"CONFIGURATION ERROR: {exc}")
        return 1
    print("BankServices environment is ready.")
    for message in messages:
        print(f"- {message}")
    if not messages:
        print("Existing valid secrets were preserved; no credentials were changed.")
    print(f"Configuration: {ENV_FILE}")
    if FIRST_LOGIN_FILE.exists():
        print(f"First admin credentials (when newly generated): {FIRST_LOGIN_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
