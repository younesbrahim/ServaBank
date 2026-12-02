"""Validate the web frontend package metadata and optional npm lockfile."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read valid JSON from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def validate_frontend(root: Path, require_lockfile: bool = False) -> list[str]:
    errors: list[str] = []
    project = root / "frontend"
    package_path = project / "package.json"
    try:
        package = read_json(package_path)
    except ValueError as exc:
        return [str(exc)]
    release_version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if package.get("version") != release_version:
        errors.append(f"frontend/package.json version {package.get('version')!r} does not match VERSION {release_version!r}")
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    dependencies = package.get("dependencies") if isinstance(package.get("dependencies"), dict) else {}
    dev_dependencies = package.get("devDependencies") if isinstance(package.get("devDependencies"), dict) else {}
    for dependency in ("react", "react-dom", "vite", "typescript"):
        if dependency not in dependencies and dependency not in dev_dependencies:
            errors.append(f"frontend is missing required dependency {dependency!r}")
    if dependencies.get("react") != dependencies.get("react-dom"):
        errors.append("frontend React and React DOM version ranges must match")
    if scripts.get("typecheck") != "tsc --noEmit --pretty false":
        errors.append("frontend typecheck script must run TypeScript without emitting files")
    if scripts.get("build") != "npm run typecheck && vite build":
        errors.append("frontend build must type-check before creating the Vite bundle")
    lock_path = project / "package-lock.json"
    if require_lockfile and not lock_path.is_file():
        errors.append("frontend/package-lock.json is required but missing")
    elif lock_path.is_file():
        try:
            lock = read_json(lock_path)
            if int(lock.get("lockfileVersion", 0)) < 2:
                errors.append("frontend/package-lock.json must use npm lockfile version 2 or newer")
            packages = lock.get("packages", {})
            root_package = packages.get("") if isinstance(packages, dict) else None
            if not isinstance(root_package, dict):
                errors.append("frontend/package-lock.json root package metadata must be an object")
                root_package = {}
            if root_package.get("name") != package.get("name"):
                errors.append("frontend/package-lock.json root name does not match package.json")
            if root_package.get("version") != release_version:
                errors.append("frontend/package-lock.json root version does not match VERSION")
            for field in ("dependencies", "devDependencies", "optionalDependencies"):
                manifest_values = package.get(field, {})
                lock_values = root_package.get(field, {})
                if not isinstance(manifest_values, dict) or not isinstance(lock_values, dict):
                    errors.append(f"frontend/package-lock.json root {field} metadata must be an object")
                elif lock_values != manifest_values:
                    errors.append(f"frontend/package-lock.json root {field} do not match package.json")
        except (ValueError, TypeError, AttributeError) as exc:
            errors.append(f"Invalid frontend/package-lock.json: {exc}")
    return errors


def validate_client(root: Path, client: str = "frontend", require_lockfile: bool = False) -> list[str]:
    """Compatibility entry point for CI; this release supports the web client only."""
    if client != "frontend":
        return [f"Unsupported client {client!r}; only the React web frontend is shipped."]
    return validate_frontend(root, require_lockfile)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--client", choices=("frontend",), default="frontend")
    parser.add_argument("--require-lockfiles", action="store_true")
    args = parser.parse_args()
    errors = validate_client(args.root.resolve(), args.client, args.require_lockfiles)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print("CLIENT_MANIFESTS_OK client=frontend lockfile=validated-when-present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
