# Database schema and migrations

## Source of truth

The executable schema is defined by `app/database.py` plus the immutable migration modules registered in `app/migrations/runner.py`. The migration ledger currently has versions **1–21**; versions 1 and 2 are the historical bootstrap baseline and versions 3–21 are incremental migration modules.

A fresh isolated SQLite bootstrap using the current source creates **53 application tables** (including the currency catalog) and the current registered SQLite trigger set. The SQLite backend is retained for compatibility and selected local utilities; PostgreSQL 16 is the primary deployment database. The exact current table/column/foreign-key view is in [`uml/database-erd.puml`](uml/database-erd.puml). Single-column unique indexes are marked `UK`; composite unique indexes are listed in entity notes and are not incorrectly represented as unique individual columns.

## Main entity groups

- Core banking: branches, users, clients, currencies, accounts, transactions, ledger entries, approvals, beneficiaries, scheduled transfers, transfer limits and risk alerts.
- Customer operations: cash sessions/movements, customer-service requests/messages/events, notifications and support threads.
- Identity/security: sessions, MFA recovery codes, email OTP challenges, virtual cards, audit events and security events.
- SEREVA Advantage: merchants, offers, applications, contracts, installments, servicing operations/journals/entries, collection mandates/attempts/runs, statement batches/lines and repayment reversals.

## Important schema details

- Money is stored as integer minor units (`*_cents`); currencies are explicit. Migration 20 introduces `currencies` as the source-of-truth catalog. DZD/EUR are seeded system currencies; additional three-letter currencies can be created only by an ADMIN through `/api/admin/currencies` and the Admin → Devises & monnaies page.
- The current ledger uses a fixed two-decimal scale. New currencies are restricted to `minor_units=2`; do not change this until amounts, formatting, rounding, reconciliation, statements and all ledger paths support per-currency scale.
- Currency codes on accounts are immutable. Database catalog guards require active catalog entries for new financial references. Currency catalog rows cannot be deleted; an unused custom currency may be deactivated, but a currency already referenced by an account, transaction, ledger, cash session, approval, limit or beneficiary/schedule is protected from deactivation.
- Cross-currency transfers and FX conversion are not implemented. Transfers remain same-currency only. SEREVA Advantage financing/collections remain DZD-only. Custom-currency interest and monthly fees are skipped until currency-specific policy variables are explicitly configured (`BANK_<CODE>_ANNUAL_INTEREST_BPS` and `BANK_<CODE>_CURRENT_ACCOUNT_MONTHLY_FEE_CENTS`).
- Posted core-ledger entries are immutable and must balance. Application services and database constraints/triggers enforce financial integrity.
- Financing servicing and reversal evidence is append-only. A due installment is not a collected installment.
- `users.client_id` is added as a PostgreSQL foreign-key constraint during the PostgreSQL bootstrap. The historical SQLite baseline retains the logical column without the same FK constraint for backward compatibility; this difference is called out in the ERD.
- Migration 19 removes legacy external identity-link metadata introduced by an older schema revision; the current runtime schema no longer stores or uses that identity link. Migration 20 creates the admin-managed currency catalog and replaces fixed DZD/EUR allow-lists with catalog-backed guards. Migration 21 removes retired device-registration and external-delivery tables created by the immutable historical version-12 migration; authenticated in-app notifications are retained.
- Some associations are not database foreign keys. For example, `advantage_collection_attempts.run_reference` is a reference string to a collection run, not a declared FK. The ERD does not invent a relational constraint for it.

## Migration safety

- Add new migrations; do not rewrite already released migration modules.
- Keep SQLite and PostgreSQL behavior aligned when changing persistence code.
- Validate fresh bootstrap, upgrades, idempotent startup, failure rollback, and relevant append-only constraints before release.
- Rehearse production upgrades against a restored staging copy and take a verified backup first.
- Never reset, drop or migrate an operator database during development. Never rewrite historical account balances, transactions or ledger rows.

Generate the ERD from the executable schema with:

```powershell
python scripts/generate_uml.py
```

The generator creates a temporary isolated SQLite database and never opens the configured operator database.
