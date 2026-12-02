"""Live PostgreSQL verification for schema, connection and deferred ledger rules.

Run after initializing BankServices PostgreSQL schema:
    python scripts/verify_postgres.py
This script writes only rolled-back probe rows.
"""
import os
import uuid
from pathlib import Path
from dotenv import load_dotenv
import psycopg

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
URL = os.getenv("DATABASE_URL", "").strip()


def main():
    if not URL.startswith(("postgresql://", "postgres://")):
        raise SystemExit("DATABASE_URL must point to PostgreSQL")
    with psycopg.connect(URL) as con:
        version = con.execute("SELECT version() ").fetchone()[0]
        migrations = {r[0] for r in con.execute("SELECT version FROM bank_schema_migrations").fetchall()}
        if 1 not in migrations or 2 not in migrations:
            raise SystemExit(f"Schema migrations 1 and 2 are required; found {sorted(migrations)}")
        triggers = {r[0] for r in con.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN ('trg_transactions_balanced_ledger','trg_ledger_entries_balanced')").fetchall()}
        if len(triggers) != 2:
            raise SystemExit(f"Expected deferred ledger triggers were not found: {sorted(triggers)}")
        print("PostgreSQL connection: PASS")
        print("Schema migrations: PASS")
        print("Deferred ledger triggers: PASS")
        print("Server:", version.splitlines()[0])

    # A mismatched journal must be rejected at deferred-constraint evaluation.
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("BEGIN")
        txid = con.execute(
            "INSERT INTO transactions(reference,transaction_type,amount_cents,status,description) VALUES(%s,%s,%s,%s,%s) RETURNING id",
            ("VERIFY-BAD-" + uuid.uuid4().hex[:12], "VERIFY", 100, "TEST", "rolled-back integrity probe"),
        ).fetchone()[0]
        con.execute("INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents) VALUES(%s,NULL,'CASH_ASSET','DEBIT',101)", (txid,))
        con.execute("INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents) VALUES(%s,NULL,'BANK_CLEARING','CREDIT',101)", (txid,))
        rejected = False
        try:
            con.execute("SET CONSTRAINTS ALL IMMEDIATE")
        except psycopg.Error:
            rejected = True
            con.execute("ROLLBACK")
        else:
            con.execute("ROLLBACK")
        if not rejected:
            raise SystemExit("FAIL: mismatched ledger was accepted")
        print("Reject mismatched ledger amount: PASS")

    # A balanced journal whose debit and credit equal the transaction amount passes.
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("BEGIN")
        txid = con.execute(
            "INSERT INTO transactions(reference,transaction_type,amount_cents,status,description) VALUES(%s,%s,%s,%s,%s) RETURNING id",
            ("VERIFY-GOOD-" + uuid.uuid4().hex[:12], "VERIFY", 100, "TEST", "rolled-back integrity probe"),
        ).fetchone()[0]
        con.execute("INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents) VALUES(%s,NULL,'CASH_ASSET','DEBIT',100)", (txid,))
        con.execute("INSERT INTO ledger_entries(transaction_id,account_id,ledger_account_code,entry_side,amount_cents) VALUES(%s,NULL,'BANK_CLEARING','CREDIT',100)", (txid,))
        con.execute("SET CONSTRAINTS ALL IMMEDIATE")
        con.execute("ROLLBACK")
        print("Accept valid balanced ledger: PASS")


if __name__ == "__main__":
    main()
