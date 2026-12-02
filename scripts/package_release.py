"""Build a sanitized source ZIP; local credentials and operator artifacts are never exported."""
from __future__ import annotations

import argparse
import fnmatch
import os
from pathlib import Path
import zipfile

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build",
    "coverage", "htmlcov", "backups", "logs", "test-results", ".playwright-cli",
}
EXCLUDED_NAMES = {"FIRST_LOGIN.txt", "DEMO_LOGIN.txt", ".DS_Store", "Thumbs.db", "credentials.json", "service-account.json", "id_rsa", "id_ed25519", "id_ecdsa"}
EXCLUDED_CASE_INSENSITIVE_NAMES = {".npmrc", ".pypirc", ".netrc", ".git-credentials"}
EXCLUDED_SUFFIXES = {
    ".pem", ".key", ".p8", ".p12", ".pfx", ".jks", ".keystore",
    ".dump", ".sqlite", ".sqlite3", ".db", ".enc",
}


def excluded(relative: Path) -> bool:
    parts = relative.parts
    name = relative.name
    if any(part in EXCLUDED_DIRS for part in parts):
        return True
    if name in EXCLUDED_NAMES or name.lower() in EXCLUDED_CASE_INSENSITIVE_NAMES or name.endswith((".pyc", ".pyo", ".log")):
        return True
    if relative.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    if name.lower().startswith(".env") and name != ".env.example":
        return True
    lowered = name.lower()
    if lowered.endswith((".dump.sha256", ".enc.sha256")):
        return True
    if lowered.startswith(("bankservices_", "bankservices-preupgrade_")) and lowered.endswith((".dump", ".dump.enc", ".sqlite3", ".sqlite3.enc", ".json", ".sha256")):
        return True
    return False


def build_archive(root: Path, destination: Path) -> int:
    root = root.resolve()
    destination = destination.resolve()
    if not (root / ".env.example").is_file():
        raise FileNotFoundError("Release root must contain .env.example")
    if destination == root or root in destination.parents:
        raise ValueError("Release ZIP must be written outside the source tree")
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(root.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(root)
                if excluded(relative):
                    continue
                # No symlink targets are followed into the release archive.
                if path.is_symlink():
                    continue
                archive.write(path, relative.as_posix())
                count += 1
        with zipfile.ZipFile(temporary, "r") as archive:
            names = archive.namelist()
            unsafe = [name for name in names if excluded(Path(name))]
            if unsafe or ".env.example" not in names:
                raise RuntimeError("Sanitized release archive verification failed")
            bad = archive.testzip()
            if bad:
                raise RuntimeError(f"Release ZIP CRC verification failed: {bad}")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    count = build_archive(args.root, args.output)
    print(f"SANITIZED_RELEASE_CREATED files={count} archive={args.output.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
