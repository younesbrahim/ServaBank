"""Single source of truth for the installed BankServices release version."""
from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def get_version() -> str:
    """Read the release version from the project root, with a safe fallback."""
    try:
        value = _VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        value = "unknown"
    # Avoid leaking arbitrary file contents into API metadata.
    if len(value) > 32 or not value or any(ch not in "0123456789.-+abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ" for ch in value):
        return "unknown"
    return value


VERSION = get_version()
