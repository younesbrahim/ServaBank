"""Read-only audit for the historical shared BankServices demo password.

This utility never changes users, passwords, accounts, or financial records.
It reports only known demo usernames whose stored password hash verifies against
that historical demo password, so administrators can rotate or deactivate them.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from app.database import connect  # noqa: E402
from app.security.passwords import verify_password  # noqa: E402

LEGACY_DEMO_PASSWORD = "BankDemo2026!"
LEGACY_DEMO_USERNAMES = ("admin", "manager", "teller", "customer")


def find_legacy_demo_accounts(connection) -> list[dict[str, object]]:
    placeholders = ",".join("?" for _ in LEGACY_DEMO_USERNAMES)
    rows = connection.execute(
        f"SELECT username, role, password_hash, active FROM users "
        f"WHERE lower(username) IN ({placeholders}) ORDER BY lower(username)",
        tuple(LEGACY_DEMO_USERNAMES),
    ).fetchall()
    findings: list[dict[str, object]] = []
    for row in rows:
        if verify_password(LEGACY_DEMO_PASSWORD, row["password_hash"]):
            findings.append(
                {
                    "username": row["username"],
                    "role": row["role"],
                    "active": bool(row["active"]),
                }
            )
    return findings


def main() -> int:
    connection = connect()
    try:
        findings = find_legacy_demo_accounts(connection)
    finally:
        connection.close()

    if findings:
        print("LEGACY DEMO CREDENTIALS DETECTED (read-only audit):")
        for item in findings:
            state = "ACTIVE" if item["active"] else "INACTIVE"
            print(f"- {item['username']} | {item['role']} | {state}")
        print("Change each affected password or deactivate the account in the Admin portal.")
        print("This script did not modify the database.")
        return 2

    print("No known legacy demo password was detected for the standard demo usernames.")
    print("This script did not modify the database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
