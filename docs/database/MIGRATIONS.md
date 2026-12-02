# Database migration policy

The migration runner is `app/migrations/runner.py`. Versions 1 and 2 are historical bootstrap migrations handled in `app/database.py`; immutable incremental migration modules 3–21 are registered explicitly in the runner. The current schema head is **21**. Version 19 removes legacy external-identity metadata from `users`; version 20 introduces the ADMIN-managed currency catalog without modifying historical account balances or ledger entries; version 21 removes the retired native-app device-token and external push-queue tables while preserving normal in-app notifications and customer support history. The original version-12 module remains unchanged because released migrations are immutable; version 21 is the forward-only cleanup for databases that already applied it.

**Current schema version: 21.**

## Required workflow

1. Add a new numbered module under `app/migrations/versions/`; do not rewrite an already released migration.
2. Support both `sqlite` and `postgresql` explicitly where the migration is used by both backends.
3. Keep financial records append-only and avoid destructive changes. Do not recalculate or rewrite existing account balances, transactions or ledger entries.
4. Add relevant indexes and constraints, with careful attention to write amplification and locking on large tables.
5. Validate fresh bootstrap, upgrade from the prior schema, idempotent startup, failure rollback and backend-specific behavior.
6. Perform PostgreSQL integration verification on a disposable database. Rehearse production upgrades on a restored staging copy.
7. Take and verify a pre-upgrade backup; confirm the restore procedure and encryption key are available before changing an operator database.

PostgreSQL startup migrations are serialized with an advisory lock. Each incremental migration and its applied-version marker are committed together. The SQLite compatibility schema is not identical in every historical detail to PostgreSQL; the `users.client_id` foreign key is an explicit PostgreSQL bootstrap constraint and is documented in the [database schema guide](../DATABASE_SCHEMA.md).

## Prohibited actions

- No `DROP DATABASE`, schema reset, destructive reseed or volume deletion during development or normal upgrades.
- Never apply destructive DDL validation to an operator database.
- No deleting or mutating posted financial journal rows or immutable evidence.
- No production index removal based only on a one-time `idx_scan = 0` observation.

For high-volume index changes, rehearse `CREATE INDEX CONCURRENTLY` separately because it cannot run inside the normal transactional migration runner.
