"""Generate a database ERD from the project's executable SQLite schema.

The generator builds an isolated temporary database by calling app.database.init_db,
then reads sqlite_master and PRAGMA metadata. It never opens the operator database.
PostgreSQL's additional users.client_id foreign key is included explicitly because
init_db() adds that constraint only on the PostgreSQL baseline.
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import tempfile
from pathlib import Path

GROUPS = {
    "Core banking": {
        "branches", "users", "clients", "accounts", "transactions", "ledger_entries",
        "approval_requests", "beneficiaries", "scheduled_transfers", "transfer_limits",
        "fraud_alerts", "iso20022_outbox",
    },
    "Customer operations": {
        "cash_sessions", "cash_movements", "customer_service_requests",
        "customer_service_request_messages", "customer_service_request_events",
        "notifications",
    },
    "Identity and security": {
        "auth_sessions", "login_attempts", "mfa_recovery_codes", "email_otp_challenges",
        "security_events", "audit_logs", "audit_chain_state", "virtual_cards",
    },
    "SEREVA Advantage": set(),
    "Platform": {"bank_schema_migrations"},
}


def _group_for(table: str) -> str:
    if table.startswith("advantage_") or table == "customer_financial_profiles":
        return "SEREVA Advantage"
    for group, names in GROUPS.items():
        if table in names:
            return group
    return "Platform"


def generate(root: Path, output: Path) -> int:
    root = root.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sereva-uml-") as temp:
        db_path = Path(temp) / "schema.sqlite"
        os.environ["DATABASE_URL"] = ""
        os.environ["BANKSERVICES_DB_PATH"] = str(db_path)
        # Import only after directing the application to this isolated schema file.
        import sys
        sys.path.insert(0, str(root))
        from app.database import init_db  # noqa: PLC0415

        init_db()
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        tables = [
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        relationships: list[tuple[str, str, str, bool, bool, str]] = []
        lines = [
            "@startuml SEREVA_DATABASE_ERD",
            "title SEREVA BANK — Database ERD (generated from executable schema)",
            "hide circle",
            "skinparam linetype ortho",
            "skinparam shadowing false",
            "skinparam packageStyle rectangle",
            "skinparam entity { BackgroundColor #F8FAFC BorderColor #334155 FontColor #0F172A }",
            "left to right direction",
            "legend bottom",
            "  PK = Primary key | FK = Foreign key | UK = Single-column unique key",
            "  Composite UNIQUE constraints are shown in entity notes; they do not imply each column is unique.",
            "  users.client_id is an explicit PostgreSQL FK; SQLite keeps the logical link for legacy tests.",
            "endlegend",
        ]
        for group in GROUPS:
            members = [name for name in tables if _group_for(name) == group]
            if not members:
                continue
            lines.append(f'package "{group}" {{')
            for table in members:
                columns = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
                fks = connection.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
                fk_cols = {fk["from"] for fk in fks}
                unique_cols: set[str] = set()
                composite_uniques: list[str] = []
                for idx in connection.execute(f'PRAGMA index_list("{table}")').fetchall():
                    if idx["unique"]:
                        index_name = idx["name"].replace('"', '""')
                        indexed_columns = [
                            col["name"] for col in connection.execute(
                                f'PRAGMA index_info("{index_name}")'
                            ).fetchall() if col["name"]
                        ]
                        # A composite UNIQUE constraint does not make each
                        # participating column individually unique.
                        if len(indexed_columns) == 1:
                            unique_cols.add(indexed_columns[0])
                        elif len(indexed_columns) > 1:
                            partial_note = " [partial index]" if idx["partial"] else ""
                            composite_uniques.append(
                                f"UNIQUE({', '.join(indexed_columns)}){partial_note}"
                            )
                lines.append(f'entity "{table}" as {table} {{')
                for col in columns:
                    marks = []
                    if col["pk"]:
                        marks.append("PK")
                    if col["name"] in fk_cols:
                        marks.append("FK")
                    if col["name"] in unique_cols:
                        marks.append("UK")
                    suffix = f' <<{", ".join(marks)}>>' if marks else ""
                    nullability = "NULL" if not col["notnull"] and not col["pk"] else "NOT NULL"
                    default = f' DEFAULT {col["dflt_value"]}' if col["dflt_value"] is not None else ""
                    lines.append(f'  {col["name"]} : {col["type"] or "ANY"} [{nullability}]{default}{suffix}')
                lines.append("}")
                if composite_uniques:
                    lines.append(f"note right of {table}")
                    lines.extend(f"  {constraint}" for constraint in sorted(composite_uniques))
                    lines.append("end note")
                for fk in fks:
                    parent = fk["table"]
                    if parent not in tables:
                        continue
                    child_fk_unique = fk["from"] in unique_cols or next(
                        (c["pk"] for c in columns if c["name"] == fk["from"]), 0
                    ) > 0
                    nullable = not next(((c["notnull"] or c["pk"]) for c in columns if c["name"] == fk["from"]), 0)
                    relationships.append((parent, table, fk["from"], nullable, child_fk_unique, ""))
            lines.append("}")

        # The PostgreSQL baseline adds this FK in a guarded DO block. SQLite's
        # historical baseline does not, so preserve and label the backend nuance.
        if "users" in tables and "clients" in tables:
            if not any(r[0] == "clients" and r[1] == "users" and r[2] == "client_id" for r in relationships):
                relationships.append(("clients", "users", "client_id", True, True, "PostgreSQL FK / SQLite logical link"))

        for parent, child, column, nullable, unique, note in sorted(relationships):
            parent_end = "o|" if nullable else "||"
            child_end = "o|" if unique else "o{"
            label = f"{column}" + (f"\\n{note}" if note else "")
            lines.append(f'{parent} {parent_end}--{child_end} {child} : "{label}"')
        lines.append("@enduml")
        output.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Produce focused subdomain ERDs as well as the complete cross-domain view.
        # Subdomain diagrams include only relationships whose two tables are in
        # the same group; the full ERD remains the authoritative cross-domain map.
        entity_blocks: dict[str, list[list[str]]] = {group: [] for group in GROUPS}
        index = 0
        while index < len(lines):
            match = re.match(r'entity ".+" as (\w+) \{', lines[index])
            if not match:
                index += 1
                continue
            table = match.group(1)
            end = index + 1
            while end < len(lines) and lines[end] != "}":
                end += 1
            block = lines[index:end + 1]
            next_line = end + 1
            if next_line < len(lines) and lines[next_line] == f"note right of {table}":
                note_end = next_line + 1
                while note_end < len(lines) and lines[note_end] != "end note":
                    note_end += 1
                block.extend(lines[next_line:note_end + 1])
                end = note_end
            entity_blocks.setdefault(_group_for(table), []).append(block)
            index = end + 1

        slugs = {
            "Core banking": "core",
            "Customer operations": "operations",
            "Identity and security": "security",
            "SEREVA Advantage": "advantage",
            "Platform": "platform",
        }
        for group, blocks in entity_blocks.items():
            if not blocks:
                continue
            members = {block[0].split(" as ", 1)[1].split(" ", 1)[0] for block in blocks}
            focused = [
                "@startuml SEREVA_DATABASE_ERD_" + slugs[group].upper(),
                f'title SEREVA BANK — {group} database ERD',
                "hide circle", "skinparam linetype ortho", "skinparam shadowing false",
                "skinparam packageStyle rectangle",
                'skinparam entity { BackgroundColor #F8FAFC BorderColor #334155 FontColor #0F172A }',
                "left to right direction",
                f'package "{group}" {{',
            ]
            for block in blocks:
                focused.extend(block)
            focused.append("}")
            for parent, child, column, nullable, unique, note in sorted(relationships):
                if parent not in members or child not in members:
                    continue
                parent_end = "o|" if nullable else "||"
                child_end = "o|" if unique else "o{"
                label = f"{column}" + (f"\\n{note}" if note else "")
                focused.append(f'{parent} {parent_end}--{child_end} {child} : "{label}"')
            focused.extend([
                f'note bottom: Cross-domain references are shown in the full database-erd.puml.',
                "@enduml",
            ])
            focused_path = output.with_name(f'database-erd-{slugs[group]}.puml')
            focused_path.write_text("\n".join(focused) + "\n", encoding="utf-8")

        connection.close()
        return len(tables)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    output = args.output or args.root / "docs" / "uml" / "database-erd.puml"
    count = generate(args.root, output)
    print(f"UML_DATABASE_ERD_OK tables={count} output={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
