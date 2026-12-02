"""Perform a non-destructive restore drill against an isolated temporary database."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED = {
    'users', 'clients', 'accounts', 'transactions', 'ledger_entries', 'audit_logs',
    'audit_chain_state', 'cash_sessions', 'cash_movements',
    'customer_service_requests', 'security_events',
}


def _verify_financial_integrity(connection) -> dict:
    """Verify core journal, account-balance and audit-chain invariants after restore."""
    from app.services.ledger_integrity import LedgerIntegrityService
    from app.services.account_reconciliation import AccountReconciliationService
    from app.services.audit_chain import verify_audit_chain

    ledger_rows = connection.execute(
        "SELECT t.id AS transaction_id, t.amount_cents AS transaction_amount_cents, "
        "COUNT(le.id) AS entry_count, "
        "COALESCE(SUM(CASE WHEN le.entry_side='DEBIT' THEN le.amount_cents ELSE 0 END),0) AS debit_total_cents, "
        "COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE 0 END),0) AS credit_total_cents, "
        "COUNT(DISTINCT le.currency) AS currency_count "
        "FROM transactions t LEFT JOIN ledger_entries le ON le.transaction_id=t.id "
        "GROUP BY t.id, t.amount_cents ORDER BY t.id DESC"
    ).fetchall()
    ledger = LedgerIntegrityService.analyze(ledger_rows)

    account_rows = connection.execute(
        "SELECT a.id AS account_id, a.balance_cents, a.currency, "
        "COALESCE(SUM(CASE WHEN le.entry_side='DEBIT' THEN le.amount_cents ELSE 0 END),0) AS debit_total_cents, "
        "COALESCE(SUM(CASE WHEN le.entry_side='CREDIT' THEN le.amount_cents ELSE 0 END),0) AS credit_total_cents "
        "FROM accounts a LEFT JOIN ledger_entries le "
        "ON le.account_id=a.id AND le.ledger_account_code='CUSTOMER_LIABILITY' "
        "GROUP BY a.id, a.balance_cents, a.currency ORDER BY a.id"
    ).fetchall()
    accounts = AccountReconciliationService.analyze(account_rows)
    audit = verify_audit_chain(connection, limit=500_000)

    problems = []
    if not ledger["healthy"]:
        problems.append(f"ledger_issues={ledger['issue_count']}")
    if not accounts["healthy"]:
        problems.append(f"account_balance_issues={accounts['issue_count']}")
    if not audit["valid"]:
        problems.append(f"audit_chain_invalid={audit.get('reason') or 'UNKNOWN'}")
    if problems:
        raise RuntimeError("Restored database failed financial integrity checks: " + ", ".join(problems))

    return {
        "ledger": {
            "healthy": ledger["healthy"],
            "checked_transactions": ledger["checked_transactions"],
        },
        "accounts": {
            "healthy": accounts["healthy"],
            "checked_accounts": accounts["checked_accounts"],
        },
        "audit_chain": {
            "valid": audit["valid"],
            "checked_events": audit["checked"],
        },
    }


def sqlite_restore_drill(archive: Path) -> dict:
    archive = archive.resolve()
    if not archive.is_file():
        raise FileNotFoundError(archive)
    import tempfile

    with tempfile.TemporaryDirectory(prefix='bankservices-restore-drill-') as folder:
        target = Path(folder) / 'restore_check.sqlite3'
        with sqlite3.connect(f'file:{archive.as_posix()}?mode=ro', uri=True) as source:
            source.row_factory = sqlite3.Row
            source_tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing_source = REQUIRED - source_tables
            if missing_source:
                raise RuntimeError('Source SQLite backup missing tables: ' + ', '.join(sorted(missing_source)))
            expected_counts = {
                name: int(source.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0])
                for name in ('users', 'accounts', 'transactions', 'cash_sessions', 'customer_service_requests', 'audit_logs')
            }
            with sqlite3.connect(target) as restored:
                source.backup(restored)

        with sqlite3.connect(f'file:{target.as_posix()}?mode=ro', uri=True) as con:
            con.row_factory = sqlite3.Row
            integrity = con.execute('PRAGMA integrity_check').fetchone()[0]
            if integrity != 'ok':
                raise RuntimeError(f'SQLite restore drill integrity check failed: {integrity}')
            fk = con.execute('PRAGMA foreign_key_check').fetchall()
            if fk:
                raise RuntimeError(f'SQLite restore drill found {len(fk)} foreign-key violations')
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = REQUIRED - tables
            if missing:
                raise RuntimeError('Restored SQLite backup missing tables: ' + ', '.join(sorted(missing)))
            counts = {
                name: int(con.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0])
                for name in expected_counts
            }
            if counts != expected_counts:
                raise RuntimeError(f'SQLite restored row counts differ from the backup: expected={expected_counts}, restored={counts}')
            financial_integrity = _verify_financial_integrity(con)
        return {
            'status': 'RESTORE_DRILL_PASSED',
            'integrity': integrity,
            'foreign_key_violations': 0,
            'row_counts': counts,
            'financial_integrity': financial_integrity,
        }


def postgres_restore_drill(archive: Path, database_url: str, pg_restore_bin='pg_restore') -> dict:
    """Restore into an isolated temporary database, inspect it, then drop it.

    This operation creates and drops a database on the PostgreSQL server. It is
    therefore disabled unless the operator explicitly sets
    ``BANK_POSTGRES_RESTORE_DRILL_ALLOW_CREATE_DROP=1``. The input archive must
    have the SHA-256 sidecar generated by BankServices backup tooling.
    """
    if os.getenv('BANK_POSTGRES_RESTORE_DRILL_ALLOW_CREATE_DROP', '') != '1':
        raise PermissionError(
            'PostgreSQL restore drill is disabled. Set '
            'BANK_POSTGRES_RESTORE_DRILL_ALLOW_CREATE_DROP=1 only for a server '
            'where temporary database creation and deletion are approved.'
        )

    archive = Path(archive).expanduser()
    if archive.is_symlink():
        raise ValueError('PostgreSQL backup archive must not be a symbolic link')
    archive = archive.resolve()
    checksum_file = archive.with_name(archive.name + '.sha256')
    if checksum_file.is_symlink() or not checksum_file.is_file():
        raise ValueError('PostgreSQL restore drill requires a regular SHA-256 sidecar')

    from scripts.postgres_backup import postgres_connection_config, validate_postgres_backup
    validate_postgres_backup(archive, pg_restore_bin)

    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row

    name = 'bs_restore_drill_' + uuid.uuid4().hex[:12]
    parsed = urlsplit(database_url)
    temp_url = urlunsplit((parsed.scheme, parsed.netloc, '/' + name, parsed.query, parsed.fragment))
    conn_args, env, _ = postgres_connection_config(database_url)
    created = False
    try:
        with psycopg.connect(database_url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            created = True
        command = [pg_restore_bin, '--no-owner', '--no-acl', '--exit-on-error', '--single-transaction', *conn_args, '--dbname', name, str(archive)]
        result = subprocess.run(command, env=env, text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout or 'pg_restore failed')[:1200])
        with psycopg.connect(temp_url, connect_timeout=10, row_factory=dict_row) as restored:
            table_rows = restored.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
            tables = {r['tablename'] for r in table_rows}
            missing = REQUIRED - tables
            if missing:
                raise RuntimeError('PostgreSQL restored backup missing tables: ' + ', '.join(sorted(missing)))
            counts = {
                name: int(restored.execute(f'SELECT COUNT(*) AS count FROM {name}').fetchone()['count'])
                for name in ('users', 'accounts', 'transactions', 'cash_sessions', 'customer_service_requests', 'audit_logs')
            }
            restored.execute('SELECT 1').fetchone()
            financial_integrity = _verify_financial_integrity(restored)
        return {
            'status': 'RESTORE_DRILL_PASSED',
            'temporary_database': name,
            'row_counts': counts,
            'financial_integrity': financial_integrity,
        }
    finally:
        if created:
            with psycopg.connect(database_url, autocommit=True) as admin:
                admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
