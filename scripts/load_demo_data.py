"""Explicitly seed a local-only SEREVA Bank demo dataset.

This script is never called by application startup. Run it through
run_demo_data.bat after the application is healthy. It is versioned and
idempotent, uses only synthetic .test identities, and skips databases that
contain non-demo business data. Every financial posting and its double-entry
journal are committed in one transaction.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.database import DB_BACKEND, transaction  # noqa: E402
from app.security.passwords import hash_password  # noqa: E402
from app.services.ledger import post_ledger  # noqa: E402

MARKER_KEY = "demo_dataset_v3"
LEGACY_MARKER_KEYS = ("demo_dataset_v1", "demo_dataset_v2")
ADVISORY_LOCK_KEY = 728_005

BRANCHES = (
    ("HQ", "Head Office", "Alger — démonstration"),
    ("ALG", "El Biar Branch", "Alger — démonstration"),
    ("ORN", "Oran Centre Branch", "Oran — démonstration"),
    ("TIA", "Tiaret Branch", "Tiaret — démonstration"),
)

# Synthetic identities only. Reserved .test e-mail domains cannot receive mail.
CUSTOMERS = (
    ("DEMO-C-1001", "Younes", "Brahim", "younes.demo@example.test", "+213550000101", "HQ", "demo_customer"),
    ("DEMO-C-1002", "Sara", "Mansouri", "sara.demo@example.test", "+213550000102", "HQ", "demo_customer2"),
    ("DEMO-C-1003", "Amine", "Khaldi", "amine.demo@example.test", "+213550000103", "HQ", "demo_customer3"),
    ("DEMO-C-1004", "Lina", "Haddad", "lina.demo@example.test", "+213550000104", "ALG", "demo_customer4"),
    ("DEMO-C-1005", "Karim", "Benaissa", "karim.demo@example.test", "+213550000105", "ALG", "demo_customer5"),
    ("DEMO-C-1006", "Ines", "Mansouri", "ines.demo@example.test", "+213550000106", "ALG", "demo_customer6"),
    ("DEMO-C-1007", "Nadir", "Rahmani", "nadir.demo@example.test", "+213550000107", "ORN", "demo_customer7"),
    ("DEMO-C-1008", "Maya", "Zeroual", "maya.demo@example.test", "+213550000108", "ORN", "demo_customer8"),
    ("DEMO-C-1009", "Salim", "Mecheri", "salim.demo@example.test", "+213550000109", "TIA", "demo_customer9"),
    ("DEMO-C-1010", "Rania", "Saidi", "rania.demo@example.test", "+213550000110", "TIA", "demo_customer10"),
    ("DEMO-C-1011", "Nabil", "Cherif", "nabil.demo@example.test", "+213550000111", "HQ", "demo_customer11"),
    ("DEMO-C-1012", "Dalia", "Kaci", "dalia.demo@example.test", "+213550000112", "HQ", "demo_customer12"),
    ("DEMO-C-1013", "Walid", "Boukhalfa", "walid.demo@example.test", "+213550000113", "ALG", "demo_customer13"),
    ("DEMO-C-1014", "Nora", "Benali", "nora.demo@example.test", "+213550000114", "ALG", "demo_customer14"),
    ("DEMO-C-1015", "Sofiane", "Amrani", "sofiane.demo@example.test", "+213550000115", "ALG", "demo_customer15"),
    ("DEMO-C-1016", "Imane", "Boudiaf", "imane.demo@example.test", "+213550000116", "ORN", "demo_customer16"),
    ("DEMO-C-1017", "Riad", "Tlemcani", "riad.demo@example.test", "+213550000117", "ORN", "demo_customer17"),
    ("DEMO-C-1018", "Loubna", "Gherbi", "loubna.demo@example.test", "+213550000118", "ORN", "demo_customer18"),
    ("DEMO-C-1019", "Bilal", "Zerrouki", "bilal.demo@example.test", "+213550000119", "TIA", "demo_customer19"),
    ("DEMO-C-1020", "Amel", "Benyahia", "amel.demo@example.test", "+213550000120", "TIA", "demo_customer20"),
)

STAFF = (
    ("demo_manager", "MANAGER", "HQ"),
    ("demo_teller", "TELLER", "HQ"),
    ("demo_manager_alger", "MANAGER", "ALG"),
    ("demo_teller_alger", "TELLER", "ALG"),
    ("demo_manager_oran", "MANAGER", "ORN"),
    ("demo_teller_oran", "TELLER", "ORN"),
    ("demo_manager_tiaret", "MANAGER", "TIA"),
    ("demo_teller_tiaret", "TELLER", "TIA"),
)

# account number, customer number, type, opening balance (cents), currency
ACCOUNTS = (
    ("DEMO-DZD-1001", "DEMO-C-1001", "COURANT", 25_000_000, "DZD"),
    ("DEMO-SAV-1001", "DEMO-C-1001", "EPARGNE", 12_500_000, "DZD"),
    ("DEMO-DZD-1002", "DEMO-C-1002", "COURANT", 8_500_000, "DZD"),
    ("DEMO-EUR-1002", "DEMO-C-1002", "COURANT", 125_000, "EUR"),
    ("DEMO-DZD-1003", "DEMO-C-1003", "COURANT", 16_500_000, "DZD"),
    ("DEMO-SAV-1003", "DEMO-C-1003", "EPARGNE", 7_000_000, "DZD"),
    ("DEMO-DZD-1004", "DEMO-C-1004", "COURANT", 6_700_000, "DZD"),
    ("DEMO-SAV-1004", "DEMO-C-1004", "EPARGNE", 3_500_000, "DZD"),
    ("DEMO-DZD-1005", "DEMO-C-1005", "COURANT", 21_000_000, "DZD"),
    ("DEMO-EUR-1005", "DEMO-C-1005", "COURANT", 215_000, "EUR"),
    ("DEMO-DZD-1006", "DEMO-C-1006", "COURANT", 9_750_000, "DZD"),
    ("DEMO-SAV-1006", "DEMO-C-1006", "EPARGNE", 4_250_000, "DZD"),
    ("DEMO-DZD-1007", "DEMO-C-1007", "COURANT", 11_800_000, "DZD"),
    ("DEMO-SAV-1007", "DEMO-C-1007", "EPARGNE", 8_000_000, "DZD"),
    ("DEMO-DZD-1008", "DEMO-C-1008", "COURANT", 5_900_000, "DZD"),
    ("DEMO-DZD-1009", "DEMO-C-1009", "COURANT", 14_200_000, "DZD"),
    ("DEMO-SAV-1009", "DEMO-C-1009", "EPARGNE", 6_400_000, "DZD"),
    ("DEMO-DZD-1010", "DEMO-C-1010", "COURANT", 10_500_000, "DZD"),
    ("DEMO-DZD-1011", "DEMO-C-1011", "COURANT", 7_800_000, "DZD"),
    ("DEMO-SAV-1011", "DEMO-C-1011", "EPARGNE", 2_200_000, "DZD"),
    ("DEMO-DZD-1012", "DEMO-C-1012", "COURANT", 9_600_000, "DZD"),
    ("DEMO-EUR-1012", "DEMO-C-1012", "COURANT", 95_000, "EUR"),
    ("DEMO-DZD-1013", "DEMO-C-1013", "COURANT", 5_200_000, "DZD"),
    ("DEMO-SAV-1013", "DEMO-C-1013", "EPARGNE", 1_800_000, "DZD"),
    ("DEMO-DZD-1014", "DEMO-C-1014", "COURANT", 11_000_000, "DZD"),
    ("DEMO-DZD-1015", "DEMO-C-1015", "COURANT", 6_400_000, "DZD"),
    ("DEMO-DZD-1016", "DEMO-C-1016", "COURANT", 8_200_000, "DZD"),
    ("DEMO-SAV-1016", "DEMO-C-1016", "EPARGNE", 2_700_000, "DZD"),
    ("DEMO-DZD-1017", "DEMO-C-1017", "COURANT", 4_900_000, "DZD"),
    ("DEMO-EUR-1017", "DEMO-C-1017", "COURANT", 180_000, "EUR"),
    ("DEMO-DZD-1018", "DEMO-C-1018", "COURANT", 13_700_000, "DZD"),
    ("DEMO-DZD-1019", "DEMO-C-1019", "COURANT", 7_400_000, "DZD"),
    ("DEMO-SAV-1019", "DEMO-C-1019", "EPARGNE", 2_500_000, "DZD"),
    ("DEMO-DZD-1020", "DEMO-C-1020", "COURANT", 9_100_000, "DZD"),
)

MERCHANT_CLIENTS = (
    ("DEMO-M-2001", "Atlas", "Electronics", "atlas.demo@example.test", "+213550000201", "ALG"),
    ("DEMO-M-2002", "Nour", "Home", "nour.home.demo@example.test", "+213550000202", "TIA"),
    ("DEMO-M-2003", "Sahara", "Mobile", "sahara.mobile.demo@example.test", "+213550000203", "ORN"),
)
MERCHANT_ACCOUNTS = (
    ("DEMO-SETTLE-2001", "DEMO-M-2001", "COURANT", 45_000_000, "DZD"),
    ("DEMO-SETTLE-2002", "DEMO-M-2002", "COURANT", 32_000_000, "DZD"),
    ("DEMO-SETTLE-2003", "DEMO-M-2003", "COURANT", 28_500_000, "DZD"),
)

# Transfers stay within one branch and one currency. Amounts are cents.
TRANSFERS = (
    ("DEMO-TX-0001", "DEMO-DZD-1001", "DEMO-DZD-1002", 150_000, "demo_teller", "Family transfer — demo"),
    ("DEMO-TX-0002", "DEMO-DZD-1002", "DEMO-DZD-1003", 75_000, "demo_teller", "Shared expenses — demo"),
    ("DEMO-TX-0003", "DEMO-DZD-1003", "DEMO-DZD-1001", 50_000, "demo_teller", "Savings transfer — demo"),
    ("DEMO-TX-0004", "DEMO-DZD-1005", "DEMO-DZD-1004", 125_000, "demo_teller_alger", "Invoice settlement — demo"),
    ("DEMO-TX-0005", "DEMO-DZD-1004", "DEMO-DZD-1006", 85_000, "demo_teller_alger", "Shared purchase — demo"),
    ("DEMO-TX-0006", "DEMO-DZD-1006", "DEMO-DZD-1005", 45_000, "demo_teller_alger", "Savings transfer — demo"),
    ("DEMO-TX-0007", "DEMO-DZD-1007", "DEMO-DZD-1008", 110_000, "demo_teller_oran", "Household transfer — demo"),
    ("DEMO-TX-0008", "DEMO-DZD-1009", "DEMO-DZD-1010", 225_000, "demo_teller_tiaret", "Education expenses — demo"),
    ("DEMO-TX-0009", "DEMO-DZD-1010", "DEMO-DZD-1009", 40_000, "demo_teller_tiaret", "Refund — demo"),
    ("DEMO-TX-0010", "DEMO-DZD-1011", "DEMO-DZD-1012", 100_000, "demo_teller", "Household transfer — demo"),
    ("DEMO-TX-0011", "DEMO-DZD-1012", "DEMO-DZD-1001", 50_000, "demo_teller", "Shared savings — demo"),
    ("DEMO-TX-0012", "DEMO-DZD-1001", "DEMO-DZD-1011", 25_000, "demo_teller", "Family contribution — demo"),
    ("DEMO-TX-0013", "DEMO-DZD-1013", "DEMO-DZD-1014", 80_000, "demo_teller_alger", "Purchase settlement — demo"),
    ("DEMO-TX-0014", "DEMO-DZD-1014", "DEMO-DZD-1015", 45_000, "demo_teller_alger", "Shared expenses — demo"),
    ("DEMO-TX-0015", "DEMO-DZD-1015", "DEMO-DZD-1004", 30_000, "demo_teller_alger", "Invoice payment — demo"),
    ("DEMO-TX-0016", "DEMO-DZD-1016", "DEMO-DZD-1017", 60_000, "demo_teller_oran", "Family support — demo"),
    ("DEMO-TX-0017", "DEMO-DZD-1017", "DEMO-DZD-1018", 45_000, "demo_teller_oran", "Shared purchase — demo"),
    ("DEMO-TX-0018", "DEMO-DZD-1018", "DEMO-DZD-1007", 35_000, "demo_teller_oran", "Household settlement — demo"),
    ("DEMO-TX-0019", "DEMO-DZD-1019", "DEMO-DZD-1020", 75_000, "demo_teller_tiaret", "Education expenses — demo"),
)


def configured_demo_password() -> str:
    password = os.getenv("BANK_DEMO_PASSWORD", "").strip()
    lowered = password.lower()
    if len(password) < 16 or any(marker in lowered for marker in ("replace", "change-this", "your-password", "demoonly", "bankdemo2026")):
        raise RuntimeError(
            "Demo data requires a unique BANK_DEMO_PASSWORD of at least 16 characters. "
            "Run run_demo_data.bat to generate and save one locally."
        )
    return password


def ensure_branch(con, code: str, name: str, address: str) -> int:
    row = con.execute("SELECT id FROM branches WHERE code=?", (code,)).fetchone()
    if row:
        return int(row["id"])
    cur = con.execute("INSERT INTO branches(code,name,address) VALUES(?,?,?)", (code, name, address))
    return int(cur.lastrowid)


def ensure_client(con, number: str, first: str, last: str, email: str, phone: str, branch_id: int) -> int:
    row = con.execute(
        "SELECT id,customer_number,email FROM clients WHERE customer_number=? OR lower(email)=lower(?) ORDER BY id LIMIT 1",
        (number, email),
    ).fetchone()
    if row:
        if row["customer_number"] != number or str(row["email"]).casefold() != email.casefold():
            raise RuntimeError(f"Demo client identity collision for {number}; no existing client was changed.")
        return int(row["id"])
    cur = con.execute(
        "INSERT INTO clients(customer_number,first_name,last_name,email,phone,branch_id) VALUES(?,?,?,?,?,?)",
        (number, first, last, email, phone, branch_id),
    )
    return int(cur.lastrowid)


def ensure_user(con, username: str, role: str, branch_id: int, password: str, client_id: int | None = None) -> tuple[int, bool]:
    row = con.execute("SELECT id,role,client_id,branch_id FROM users WHERE username=?", (username,)).fetchone()
    if row:
        expected_client = int(client_id) if client_id is not None else None
        actual_client = int(row["client_id"]) if row["client_id"] is not None else None
        actual_branch = int(row["branch_id"]) if row["branch_id"] is not None else None
        if row["role"] != role or actual_client != expected_client or actual_branch != int(branch_id):
            raise RuntimeError(f"Existing {username} account does not match the demo identity; its access was not changed.")
        return int(row["id"]), False
    cur = con.execute(
        "INSERT INTO users(username,password_hash,role,client_id,branch_id) VALUES(?,?,?,?,?)",
        (username, hash_password(password), role, client_id, branch_id),
    )
    return int(cur.lastrowid), True


def ensure_account(con, number: str, client_id: int, account_type: str, cents: int, currency: str, branch_id: int) -> tuple[int, bool]:
    row = con.execute(
        "SELECT id,client_id,account_type,currency,branch_id FROM accounts WHERE account_number=?", (number,)
    ).fetchone()
    if row:
        if (int(row["client_id"]) != int(client_id) or row["account_type"] != account_type
                or row["currency"] != currency or int(row["branch_id"]) != int(branch_id)):
            raise RuntimeError(f"Existing demo account {number} does not match its dataset identity; no balance was changed.")
        return int(row["id"]), False
    cur = con.execute(
        "INSERT INTO accounts(account_number,client_id,account_type,balance_cents,branch_id,currency) VALUES(?,?,?,?,?,?)",
        (number, client_id, account_type, cents, branch_id, currency),
    )
    account_id = int(cur.lastrowid)
    opening_reference = f"DEMO-OPEN-{number}"
    opening = con.execute(
        "INSERT INTO transactions(reference,transaction_type,source_account_id,amount_cents,status,description,currency) "
        "VALUES(?,?,?,?,?,?,?)",
        (opening_reference, "OPENING", account_id, cents, "COMPLETED", "Opening balance — demo dataset", currency),
    )
    post_ledger(con, int(opening.lastrowid), [
        (None, "CASH_ASSET", "DEBIT", cents),
        (account_id, "CUSTOMER_LIABILITY", "CREDIT", cents),
    ])
    return account_id, True


def _database_has_business_data(con) -> bool:
    for table in ("clients", "accounts", "transactions"):
        if int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) > 0:
            return True
    return False


def _is_legacy_demo_database(con) -> bool:
    placeholders = ",".join("?" for _ in LEGACY_MARKER_KEYS)
    marker = con.execute(
        f"SELECT 1 FROM bankservices_seed_markers WHERE marker_key IN ({placeholders}) LIMIT 1",
        LEGACY_MARKER_KEYS,
    ).fetchone()
    if not marker:
        return False
    # Earlier demo versions may be extended only when every existing business
    # identity and transaction is visibly owned by the synthetic dataset.
    non_demo_clients = int(con.execute("SELECT COUNT(*) FROM clients WHERE customer_number NOT LIKE 'DEMO-%'").fetchone()[0])
    non_demo_accounts = int(con.execute("SELECT COUNT(*) FROM accounts WHERE account_number NOT LIKE 'DEMO-%'").fetchone()[0])
    non_demo_transactions = int(con.execute(
        "SELECT COUNT(*) FROM transactions WHERE reference NOT LIKE 'DEMO-%' AND reference NOT LIKE 'LEGACY-OPEN-%'"
    ).fetchone()[0])
    return non_demo_clients == 0 and non_demo_accounts == 0 and non_demo_transactions == 0


def _ensure_transfer(con, reference: str, source_number: str, destination_number: str, cents: int,
                     actor_id: int, description: str) -> bool:
    key = f"{reference}-KEY"
    request_hash = hashlib.sha256(f"{source_number}|{destination_number}|{cents}|DZD".encode()).hexdigest()
    existing = con.execute("SELECT id,source_account_id,destination_account_id,amount_cents,currency FROM transactions WHERE reference=? OR idempotency_key=?",
                           (reference, key)).fetchone()
    if existing:
        return False
    source = con.execute("SELECT id,balance_cents,currency,status,branch_id FROM accounts WHERE account_number=?", (source_number,)).fetchone()
    destination = con.execute("SELECT id,balance_cents,currency,status,branch_id FROM accounts WHERE account_number=?", (destination_number,)).fetchone()
    if not source or not destination:
        raise RuntimeError(f"Demo transfer {reference} references a missing account.")
    if (source["currency"] != destination["currency"] or source["currency"] != "DZD"
            or int(source["branch_id"]) != int(destination["branch_id"])
            or source["status"] != "ACTIVE" or destination["status"] != "ACTIVE"):
        raise RuntimeError(f"Demo transfer {reference} violates the branch, currency or account-status rules.")
    debit = con.execute(
        "UPDATE accounts SET balance_cents=balance_cents-?,version=version+1 WHERE id=? AND status='ACTIVE' AND balance_cents>=?",
        (cents, source["id"], cents),
    )
    if debit.rowcount != 1:
        raise RuntimeError(f"Demo transfer {reference} does not have enough source funds.")
    credit = con.execute(
        "UPDATE accounts SET balance_cents=balance_cents+?,version=version+1 WHERE id=? AND status='ACTIVE'",
        (cents, destination["id"]),
    )
    if credit.rowcount != 1:
        raise RuntimeError(f"Demo transfer {reference} destination is not active.")
    created = con.execute(
        "INSERT INTO transactions(reference,transaction_type,source_account_id,destination_account_id,amount_cents,status,description,idempotency_key,request_hash,created_by,currency) "
        "VALUES(?,?,?,?,?,'COMPLETED',?,?,?,?, 'DZD')",
        (reference, "TRANSFER", source["id"], destination["id"], cents, description, key, request_hash, actor_id),
    )
    post_ledger(con, int(created.lastrowid), [
        (int(source["id"]), "CUSTOMER_LIABILITY", "DEBIT", cents),
        (int(destination["id"]), "CUSTOMER_LIABILITY", "CREDIT", cents),
    ])
    return True


def _ensure_pending_approval(
    con, teller_id: int, source_id: int, destination_id: int,
    *, reference: str = "DEMO-AP-0001", cents: int = 15_000_000,
) -> bool:
    key = f"{reference}-KEY"
    if con.execute("SELECT 1 FROM approval_requests WHERE reference=? OR idempotency_key=?", (reference, key)).fetchone():
        return False
    fingerprint = hashlib.sha256(f"TRANSFER|{source_id}|{destination_id}|{cents}|DZD".encode()).hexdigest()
    con.execute(
        "INSERT INTO approval_requests(reference,request_type,source_account_id,destination_account_id,amount_cents,description,status,idempotency_key,request_hash,requested_by,currency) "
        "VALUES(?, 'TRANSFER', ?, ?, ?, ?, 'PENDING', ?, ?, ?, 'DZD')",
        (reference, source_id, destination_id, cents, "Large transfer awaiting staff approval — demo", key, fingerprint, teller_id),
    )
    return True


def _ensure_beneficiary(con, user_id: int, destination_id: int, account_number: str, holder_name: str) -> bool:
    if con.execute("SELECT 1 FROM beneficiaries WHERE user_id=? AND destination_account_id=?", (user_id, destination_id)).fetchone():
        return False
    account = con.execute("SELECT currency FROM accounts WHERE id=?", (destination_id,)).fetchone()
    if not account:
        raise RuntimeError("A demo beneficiary account is missing.")
    con.execute(
        "INSERT INTO beneficiaries(user_id,destination_account_id,nickname,account_number,holder_name_snapshot,currency,status) "
        "VALUES(?,?,?,?,?,?,'VERIFIED')",
        (user_id, destination_id, holder_name, account_number, holder_name, account["currency"]),
    )
    return True


def _ensure_notification(con, user_id: int, category: str, title: str, message: str,
                         entity_type: str = "", entity_id: int | None = None) -> bool:
    if con.execute("SELECT 1 FROM notifications WHERE user_id=? AND category=? AND title=? AND entity_type=? AND COALESCE(entity_id,0)=COALESCE(?,0)",
                   (user_id, category, title, entity_type, entity_id)).fetchone():
        return False
    con.execute(
        "INSERT INTO notifications(user_id,category,title,message,entity_type,entity_id) VALUES(?,?,?,?,?,?)",
        (user_id, category, title, message, entity_type, entity_id),
    )
    return True


def _advantage_application_insert_sql(reviewer_id: int | None) -> str:
    """Build the demo application INSERT without an untyped nullable bind.

    PostgreSQL cannot infer the type of a placeholder used only by ``? IS NULL``
    (translated to ``%s IS NULL``). The timestamp expression is selected from
    two fixed SQL literals; all data values remain bound parameters.
    """
    reviewed_at_expression = "CURRENT_TIMESTAMP" if reviewer_id is not None else "NULL"
    return (
        "INSERT INTO advantage_applications(reference,offer_id,client_id,status,eligibility_snapshot,reviewed_by,review_note,reviewed_at) "
        f"VALUES(?,?,?,?,?,?,?,{reviewed_at_expression})"
    )


def _ensure_advantage_demo(con, admin_id: int, manager_id: int, customer_ids: dict[str, int], customer_user_ids: dict[str, int], account_ids: dict[str, int]) -> dict[str, int]:
    created = {"merchants": 0, "offers": 0, "applications": 0, "profiles": 0}
    merchants = (
        ("DEMO-MERCHANT-ATLAS", "Atlas Electronics Demo", "DEMO-REG-ATLAS-001", "DEMO-SETTLE-2001"),
        ("DEMO-MERCHANT-NOUR", "Nour Home Demo", "DEMO-REG-NOUR-001", "DEMO-SETTLE-2002"),
        ("DEMO-MERCHANT-SAHARA", "Sahara Mobile Demo", "DEMO-REG-SAHARA-001", "DEMO-SETTLE-2003"),
    )
    merchant_ids: dict[str, int] = {}
    for code, legal_name, registration, settlement_number in merchants:
        settlement_id = account_ids[settlement_number]
        row = con.execute("SELECT id,settlement_account_id FROM advantage_merchants WHERE merchant_code=?", (code,)).fetchone()
        if row:
            if int(row["settlement_account_id"]) != settlement_id:
                raise RuntimeError(f"Demo merchant {code} is linked to a different settlement account.")
            merchant_ids[code] = int(row["id"])
            continue
        cur = con.execute(
            "INSERT INTO advantage_merchants(merchant_code,legal_name,registration_reference,settlement_account_id,status,created_by,verified_by,verified_at,settlement_account_evidence_reference) "
            "VALUES(?,?,?,?, 'ACTIVE', ?, ?, CURRENT_TIMESTAMP, ?)",
            (code, legal_name, registration, settlement_id, admin_id, admin_id, f"DEMO-EVIDENCE-{code}"),
        )
        merchant_id = int(cur.lastrowid)
        merchant_ids[code] = merchant_id
        con.execute("INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('MERCHANT',?,?, 'CREATED', ?)",
                    (merchant_id, admin_id, code))
        con.execute("INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('MERCHANT',?,?, 'VERIFIED', ?)",
                    (merchant_id, admin_id, "Synthetic demo merchant verified for local demonstration"))
        created["merchants"] += 1

    offers = (
        ("DEMO-OFFER-LAPTOP", "Laptop — monthly plan", "Portable professional", merchant_ids["DEMO-MERCHANT-ATLAS"], 28_000_000, 26_000_000, 4_000_000, 27_000_000, 12, 4_000_000),
        ("DEMO-OFFER-FURNITURE", "Home furniture — monthly plan", "Living room set", merchant_ids["DEMO-MERCHANT-NOUR"], 18_000_000, 17_000_000, 2_000_000, 17_800_000, 10, 3_000_000),
        ("DEMO-OFFER-PHONE", "Smartphone — monthly plan", "Flagship smartphone", merchant_ids["DEMO-MERCHANT-SAHARA"], 16_500_000, 15_900_000, 2_500_000, 16_000_000, 12, 3_500_000),
        ("DEMO-OFFER-MONITOR", "Professional monitor — monthly plan", "Office display", merchant_ids["DEMO-MERCHANT-ATLAS"], 9_500_000, 9_100_000, 1_000_000, 9_300_000, 8, 2_500_000),
        ("DEMO-OFFER-APPLIANCE", "Home appliance — monthly plan", "Energy efficient appliance", merchant_ids["DEMO-MERCHANT-NOUR"], 22_000_000, 20_900_000, 3_000_000, 21_200_000, 12, 4_000_000),
        ("DEMO-OFFER-TABLET", "Tablet — monthly plan", "Study and work tablet", merchant_ids["DEMO-MERCHANT-SAHARA"], 8_400_000, 8_000_000, 1_000_000, 8_100_000, 10, 2_000_000),
    )
    offer_ids: dict[str, int] = {}
    for code, title, product, merchant_id, cash, promo, down, total, count, min_income in offers:
        row = con.execute("SELECT id,merchant_id FROM advantage_offers WHERE offer_code=?", (code,)).fetchone()
        if row:
            if int(row["merchant_id"]) != merchant_id:
                raise RuntimeError(f"Demo offer {code} is linked to a different merchant.")
            offer_ids[code] = int(row["id"])
            continue
        cur = con.execute(
            "INSERT INTO advantage_offers(offer_code,title,description,merchant_id,product_name,currency,cash_price_cents,promotional_price_cents,down_payment_cents,total_repayment_cents,installment_count,first_due_days,minimum_tenure_months,minimum_income_cents,maximum_debt_ratio_bps,status,published_at,created_by) "
            "VALUES(?,?,?,?,?,'DZD',?,?,?,?,?,30,0,?,3500,'PUBLISHED',CURRENT_TIMESTAMP,?)",
            (code, title, "Synthetic financing offer for demonstration only", merchant_id, product, cash, promo, down, total, count, min_income, admin_id),
        )
        offer_id = int(cur.lastrowid)
        offer_ids[code] = offer_id
        con.execute("INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('OFFER',?,?, 'PUBLISHED', ?)",
                    (offer_id, admin_id, code))
        created["offers"] += 1

    profiles = (
        ("DEMO-C-1001", 12_000_000, 1_000_000),
        ("DEMO-C-1003", 9_000_000, 1_000_000),
        ("DEMO-C-1004", 14_000_000, 1_500_000),
        ("DEMO-C-1007", 8_500_000, 900_000),
        ("DEMO-C-1011", 10_500_000, 900_000),
        ("DEMO-C-1013", 7_500_000, 800_000),
        ("DEMO-C-1016", 8_800_000, 750_000),
        ("DEMO-C-1019", 9_300_000, 1_100_000),
    )
    for customer_number, income, obligations in profiles:
        client_id = customer_ids[customer_number]
        existing = con.execute("SELECT monthly_net_income_cents,monthly_obligations_cents FROM customer_financial_profiles WHERE client_id=?", (client_id,)).fetchone()
        if existing:
            if int(existing["monthly_net_income_cents"]) != income or int(existing["monthly_obligations_cents"]) != obligations:
                raise RuntimeError(f"Demo financial profile for {customer_number} differs from the packaged sample; it was not changed.")
            continue
        # customer_financial_profiles uses client_id as its primary key, not id.
        # PgConnection must not append the generic RETURNING id clause here.
        con.execute(
            "INSERT INTO customer_financial_profiles(client_id,monthly_net_income_cents,monthly_obligations_cents,evidence_reference,verified_by,review_note) VALUES(?,?,?,?,?,?)",
            (client_id, income, obligations, f"DEMO-INCOME-{customer_number}", admin_id, "Synthetic income evidence for local demonstration only"),
        )
        created["profiles"] += 1

    applications = (
        ("DEMO-ADV-APP-0001", "DEMO-OFFER-LAPTOP", "DEMO-C-1001", "SUBMITTED", None, "Awaiting initial review"),
        ("DEMO-ADV-APP-0002", "DEMO-OFFER-FURNITURE", "DEMO-C-1003", "IN_REVIEW", manager_id, "Review in progress — demo"),
        ("DEMO-ADV-APP-0003", "DEMO-OFFER-LAPTOP", "DEMO-C-1004", "APPROVED", admin_id, "Approved sample application — demo"),
        ("DEMO-ADV-APP-0004", "DEMO-OFFER-MONITOR", "DEMO-C-1011", "REJECTED", manager_id, "Debt ratio above sample policy threshold — demo"),
        ("DEMO-ADV-APP-0005", "DEMO-OFFER-TABLET", "DEMO-C-1016", "SUBMITTED", None, "New application awaiting review — demo"),
        ("DEMO-ADV-APP-0006", "DEMO-OFFER-PHONE", "DEMO-C-1019", "IN_REVIEW", manager_id, "Income evidence review — demo"),
    )
    for reference, offer_code, customer_number, status, reviewer_id, note in applications:
        offer_id = offer_ids[offer_code]
        client_id = customer_ids[customer_number]
        row = con.execute("SELECT id,status FROM advantage_applications WHERE reference=? OR (offer_id=? AND client_id=?)",
                          (reference, offer_id, client_id)).fetchone()
        if row:
            continue
        snapshot = json.dumps({"eligible": True, "reasons": [], "demo": True, "currency": "DZD"}, separators=(",", ":"))
        cur = con.execute(
            _advantage_application_insert_sql(reviewer_id),
            (reference, offer_id, client_id, status, snapshot, reviewer_id, note),
        )
        app_id = int(cur.lastrowid)
        con.execute("INSERT INTO advantage_events(entity_type,entity_id,actor_user_id,event_type,details) VALUES('APPLICATION',?,?,?,?)",
                    (app_id, reviewer_id or customer_user_ids[customer_number], status, reference))
        created["applications"] += 1

    return created


def seed_demo_data() -> dict[str, object]:
    demo_password = configured_demo_password()
    created_users: list[str] = []
    made_accounts = 0
    made_transfers = 0
    made_clients = 0
    made_notifications = 0
    created_beneficiaries = 0
    created_approvals = 0
    with transaction() as con:
        if DB_BACKEND == "postgresql":
            con.execute("SELECT pg_advisory_xact_lock(?)", (ADVISORY_LOCK_KEY,))
        con.execute(
            "CREATE TABLE IF NOT EXISTS bankservices_seed_markers "
            "(marker_key TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        if con.execute("SELECT 1 FROM bankservices_seed_markers WHERE marker_key=?", (MARKER_KEY,)).fetchone():
            return {"status": "already_seeded", "users": 0, "clients": 0, "accounts": 0, "transactions": 0, "ledger_entries": 0}

        legacy_demo = _is_legacy_demo_database(con)
        if _database_has_business_data(con) and not legacy_demo:
            con.execute("INSERT INTO bankservices_seed_markers(marker_key) VALUES(?) ON CONFLICT(marker_key) DO NOTHING", (MARKER_KEY,))
            return {"status": "skipped_existing_data", "users": 0, "clients": 0, "accounts": 0, "transactions": 0, "ledger_entries": 0}

        admin = con.execute("SELECT id FROM users WHERE role='ADMIN' AND active=1 ORDER BY id LIMIT 1").fetchone()
        if not admin:
            raise RuntimeError("An active ADMIN account is required before loading the complete demo dataset. No demo records were committed.")
        admin_id = int(admin["id"])

        branch_ids = {code: ensure_branch(con, code, name, address) for code, name, address in BRANCHES}
        customer_ids: dict[str, int] = {}
        customer_user_ids: dict[str, int] = {}
        for number, first, last, email, phone, branch_code, username in CUSTOMERS:
            branch_id = branch_ids[branch_code]
            client_id = ensure_client(con, number, first, last, email, phone, branch_id)
            customer_ids[number] = client_id
            customer_user_id, created = ensure_user(con, username, "CUSTOMER", branch_id, demo_password, client_id)
            customer_user_ids[number] = customer_user_id
            if created:
                created_users.append(username)

        staff_ids: dict[str, int] = {}
        for username, role, branch_code in STAFF:
            user_id, created = ensure_user(con, username, role, branch_ids[branch_code], demo_password)
            staff_ids[username] = user_id
            if created:
                created_users.append(username)

        for number, first, last, email, phone, branch_code in MERCHANT_CLIENTS:
            client_id = ensure_client(con, number, first, last, email, phone, branch_ids[branch_code])
            customer_ids[number] = client_id

        account_ids: dict[str, int] = {}
        for number, customer_number, account_type, cents, currency in ACCOUNTS:
            account_number_owner = next(item for item in CUSTOMERS if item[0] == customer_number)
            branch_id = branch_ids[account_number_owner[5]]
            account_id, created = ensure_account(con, number, customer_ids[customer_number], account_type, cents, currency, branch_id)
            account_ids[number] = account_id
            made_accounts += int(created)
        for number, customer_number, account_type, cents, currency in MERCHANT_ACCOUNTS:
            branch_code = {"DEMO-M-2001": "ALG", "DEMO-M-2002": "TIA", "DEMO-M-2003": "ORN"}[customer_number]
            account_id, created = ensure_account(con, number, customer_ids[customer_number], account_type, cents, currency, branch_ids[branch_code])
            account_ids[number] = account_id
            made_accounts += int(created)

        for reference, source_number, destination_number, cents, actor_username, description in TRANSFERS:
            if _ensure_transfer(con, reference, source_number, destination_number, cents, staff_ids[actor_username], description):
                made_transfers += 1

        source_id = account_ids["DEMO-DZD-1001"]
        destination_id = account_ids["DEMO-DZD-1003"]
        created_approvals = int(_ensure_pending_approval(con, staff_ids["demo_teller"], source_id, destination_id))
        created_approvals += int(_ensure_pending_approval(
            con, staff_ids["demo_teller_alger"], account_ids["DEMO-DZD-1005"], account_ids["DEMO-DZD-1006"],
            reference="DEMO-AP-0002", cents=12_500_000,
        ))

        created_beneficiaries += int(_ensure_beneficiary(
            con, customer_user_ids["DEMO-C-1001"], account_ids["DEMO-DZD-1003"], "DEMO-DZD-1003", "Amine Khaldi — demo"
        ))
        created_beneficiaries += int(_ensure_beneficiary(
            con, customer_user_ids["DEMO-C-1004"], account_ids["DEMO-DZD-1005"], "DEMO-DZD-1005", "Karim Benaissa — demo"
        ))
        created_beneficiaries += int(_ensure_beneficiary(
            con, customer_user_ids["DEMO-C-1007"], account_ids["DEMO-DZD-1008"], "DEMO-DZD-1008", "Maya Zeroual — demo"
        ))
        for customer_number, destination_number in (
            ("DEMO-C-1011", "DEMO-DZD-1012"),
            ("DEMO-C-1013", "DEMO-DZD-1014"),
            ("DEMO-C-1016", "DEMO-DZD-1017"),
            ("DEMO-C-1019", "DEMO-DZD-1020"),
            ("DEMO-C-1012", "DEMO-DZD-1001"),
        ):
            destination_owner = next(item for item in CUSTOMERS if item[0] == destination_number.replace("DEMO-DZD-", "DEMO-C-")) if destination_number.startswith("DEMO-DZD-") and destination_number.replace("DEMO-DZD-", "DEMO-C-") in customer_ids else None
            holder = destination_owner[1] + " " + destination_owner[2] if destination_owner else "SEREVA demo customer"
            created_beneficiaries += int(_ensure_beneficiary(
                con, customer_user_ids[customer_number], account_ids[destination_number], destination_number, holder
            ))

        advantage_counts = _ensure_advantage_demo(con, admin_id, staff_ids["demo_manager"], customer_ids, customer_user_ids, account_ids)

        made_notifications += int(_ensure_notification(
            con, staff_ids["demo_manager"], "APPROVAL", "Demo transfer awaiting review",
            "A synthetic large transfer is waiting for staff approval.", "APPROVAL_REQUEST", None,
        ))
        made_notifications += int(_ensure_notification(
            con, staff_ids["demo_teller"], "SYSTEM", "Demo workspace ready",
            "Synthetic customers, DZD/EUR accounts and sample activity are available.",
        ))
        for customer_number, title, message in (
            ("DEMO-C-1001", "Welcome to SEREVA demo", "Your synthetic demo accounts and sample transfer history are ready."),
            ("DEMO-C-1003", "Transfer received — demo", "A sample transfer has been recorded in your demo account."),
            ("DEMO-C-1004", "SEREVA Advantage update — demo", "A sample financing application is available in your customer space."),
            ("DEMO-C-1007", "Welcome to your customer space", "Review your synthetic accounts, beneficiaries and recent activity."),
            ("DEMO-C-1011", "Your Advantage application", "A sample financing request is available for review."),
            ("DEMO-C-1012", "A transfer was recorded", "A sample transfer appears in your activity history."),
            ("DEMO-C-1013", "Welcome to the Alger branch demo", "Your synthetic current and savings accounts are ready."),
            ("DEMO-C-1016", "New financing offer", "Explore the sample Advantage tablet offer."),
            ("DEMO-C-1017", "Transfer received", "A sample transfer has been added to your demo account."),
            ("DEMO-C-1019", "Application under review", "Your synthetic Advantage application is being reviewed."),
            ("DEMO-C-1020", "Welcome to SEREVA demo", "Your local demonstration workspace is ready."),
        ):
            made_notifications += int(_ensure_notification(con, customer_user_ids[customer_number], "SYSTEM", title, message))

        con.execute("INSERT INTO bankservices_seed_markers(marker_key) VALUES(?) ON CONFLICT(marker_key) DO NOTHING", (MARKER_KEY,))

    return {
        "status": "seeded", "users": len(created_users), "clients": len(CUSTOMERS) + len(MERCHANT_CLIENTS),
        "accounts": made_accounts, "transactions": made_accounts + made_transfers,
        "ledger_entries": (made_accounts * 2) + (made_transfers * 2), "transfers": made_transfers,
        "approvals": created_approvals, "beneficiaries": created_beneficiaries,
        "notifications": made_notifications, **advantage_counts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Load the SEREVA Bank demo dataset")
    parser.add_argument("--apply", action="store_true", help="explicitly insert demo data; never runs during normal application startup")
    args = parser.parse_args()
    print(f"Database backend: {DB_BACKEND}")
    print("Demo customers: demo_customer through demo_customer20")
    print("Demo staff: manager/teller accounts for HQ, Alger, Oran and Tiaret branches")
    print("Demo dataset includes DZD/EUR accounts, balanced transfer history, two pending approvals, beneficiaries, notifications and Advantage sample merchants, offers, profiles and applications.")
    if not args.apply:
        print("DRY RUN ONLY. Run run_demo_data.bat (or pass --apply in a controlled environment) to insert demo records.")
        return 0
    result = seed_demo_data()
    print(f"Demo seed status: {result['status']}")
    if result["status"] == "seeded":
        for key in ("users", "clients", "accounts", "transactions", "ledger_entries", "transfers", "approvals", "beneficiaries", "notifications", "merchants", "offers", "profiles", "applications"):
            print(f"New demo {key}: {result.get(key, 0)}")
        print("Demo credentials are stored in the local DEMO_LOGIN.txt file. Change demo passwords before LAN use.")
    elif result["status"] == "skipped_existing_data":
        print("Database contains business data not owned by this demo loader. No demo records were inserted or changed.")
    else:
        print("This demo dataset version has already been applied; no records were changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
