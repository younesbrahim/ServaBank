"""Create or recover a local demo password without rotating existing credentials.

The password remains in the user's local .env and DEMO_LOGIN.txt only. This
utility is invoked by run_demo_data.bat and is never part of normal startup.
"""
from __future__ import annotations

import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.setup_windows_env import is_placeholder, parse_env, set_env_value  # noqa: E402

ENV_FILE = ROOT / ".env"
DEMO_LOGIN_FILE = ROOT / "DEMO_LOGIN.txt"


def _valid_password(value: str | None) -> bool:
    return bool(value and len(value) >= 16 and not is_placeholder(value))


def _password_from_note(path: Path) -> str | None:
    if not path.exists():
        return None
    match = re.search(r"(?im)^Password:\s*(\S+)\s*$", path.read_text(encoding="utf-8", errors="replace"))
    return match.group(1).strip() if match else None


def prepare_demo_credentials() -> tuple[str, str]:
    if not ENV_FILE.is_file():
        raise RuntimeError(".env is missing. Run run_windows.bat first, then run run_demo_data.bat.")

    text = ENV_FILE.read_text(encoding="utf-8-sig")
    values = parse_env(text)
    note_password = _password_from_note(DEMO_LOGIN_FILE)
    configured_password = values.get("BANK_DEMO_PASSWORD", "").strip()

    # Prefer the password note when it is valid: it represents the credential
    # most likely used for demo users already stored in the database.
    if _valid_password(note_password):
        password = note_password
        action = "reused existing DEMO_LOGIN.txt credential"
    elif _valid_password(configured_password):
        password = configured_password
        action = "reused existing .env demo password"
    else:
        password = secrets.token_urlsafe(32)
        action = "generated a new unique demo password"

    if configured_password != password:
        text = set_env_value(text, "BANK_DEMO_PASSWORD", password)
    # Make the non-automatic behavior explicit even in older local .env files.
    if values.get("BANK_LOAD_DEMO_DATA", "false").strip().lower() != "false":
        text = set_env_value(text, "BANK_LOAD_DEMO_DATA", "false")
    ENV_FILE.write_text(text, encoding="utf-8", newline="\n")

    desired_note = (
        "BankServices local demo credentials\n"
        "===================================\n\n"
        "These accounts are for local demonstration only.\n"
        "Change demo passwords before allowing LAN access.\n\n"
        "Usernames: demo_manager, demo_teller, demo_manager_alger, demo_teller_alger, demo_manager_oran, demo_teller_oran, demo_manager_tiaret, demo_teller_tiaret, demo_customer through demo_customer20\n"
        f"Password: {password}\n\n"
        "The demo loader runs only when explicitly requested through run_demo_data.bat.\n"
        "It is one-time/idempotent and skips a database that already has customer, account, or transaction data.\n"
        "Changing this password does not reset passwords of users already stored in the database.\n"
    )
    current_note = DEMO_LOGIN_FILE.read_text(encoding="utf-8", errors="replace") if DEMO_LOGIN_FILE.exists() else ""
    if current_note != desired_note:
        DEMO_LOGIN_FILE.write_text(desired_note, encoding="utf-8")
        if sys.platform != "win32":
            DEMO_LOGIN_FILE.chmod(0o600)

    return password, action


def main() -> int:
    try:
        _password, action = prepare_demo_credentials()
    except (OSError, RuntimeError) as exc:
        print(f"DEMO CONFIGURATION ERROR: {exc}")
        return 1
    print(f"Demo credentials ready: {action}.")
    print(f"Saved locally in: {DEMO_LOGIN_FILE}")
    print("The password itself is not printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
