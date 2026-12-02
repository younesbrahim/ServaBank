# SEREVA BANK demo data

Demo records are opt-in. Normal application startup never inserts them. First start the application with `run_windows.bat`, wait until the API is ready, then run `run_demo_data.bat` to insert the synthetic dataset. The Windows runner prepares or recovers `BANK_DEMO_PASSWORD` automatically at this explicit step, after the readiness check; it reuses `.env` or `DEMO_LOGIN.txt` before generating a new password.

## Demo identities

All demo identities use one local demo password recorded in the private, unbundled `DEMO_LOGIN.txt` file. Never share that file or expose demo accounts to real customers.

| Username pattern | Role | Branch |
|---|---|---|
| `demo_customer` through `demo_customer20` | CUSTOMER | HQ / Alger / Oran / Tiaret |
| `demo_manager` | MANAGER | HQ |
| `demo_teller` | TELLER | HQ |
| `demo_manager_alger`, `demo_teller_alger` | MANAGER / TELLER | Alger |
| `demo_manager_oran`, `demo_teller_oran` | MANAGER / TELLER | Oran |
| `demo_manager_tiaret`, `demo_teller_tiaret` | MANAGER / TELLER | Tiaret |

## Sample records

The current `demo_dataset_v3` loader creates synthetic sample content:

- 4 branches, 20 individual customers and 3 merchant clients.
- 8 branch staff demo users plus 20 customer users.
- 37 DZD/EUR customer and merchant accounts.
- 37 opening transactions and 19 completed transfer examples, with 112 balanced ledger entries.
- 2 pending approval requests, 8 verified beneficiaries and 13 private notifications.
- The loader requires an active initial ADMIN account, then creates 3 active Advantage demo merchants, 6 published offers, 8 verified synthetic income profiles and 6 financing applications in different review states.

The loader uses `.test` email addresses and DEMO-prefixed identifiers. It creates no real payment, external settlement, or bank-network operation.

## Safety

- Run `run_windows.bat` first; PostgreSQL and the API must be healthy.
- The Windows demo runner invokes `scripts/prepare_demo_credentials.py` only after a user explicitly starts `run_demo_data.bat` and API readiness is confirmed.
- The seeder performs all inserts in one transaction. A version marker and deterministic demo references prevent duplicate seed runs.
- A database with pre-existing customer, account or transaction data is skipped unless it carries the known older demo-only marker and every existing client/account and transaction reference is demo-owned.
- Existing records, balances, credentials and real users are never overwritten by the demo loader. If an existing demo username is already present, its password is not reset.
- Change demo passwords before any LAN demonstration. Do not use demo identities for real customers.
- The generated `DEMO_LOGIN.txt` is local-only and excluded from release ZIPs.
