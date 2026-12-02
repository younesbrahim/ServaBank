# SEREVA BANK 1.0.0

**A local-first banking management simulator with a responsive web portal and a PostgreSQL-backed API.**

> **Important product boundary:** SEREVA BANK is an educational and operational workflow simulator. It is not a licensed bank, payment institution, card issuer, AML/KYC platform, or a production payment gateway. It is not connected to Visa, Mastercard, SWIFT, a central bank, or external settlement rails. Never use it to hold real customer funds or represent simulated card data as valid payment credentials.

## What the system does

SEREVA BANK models branch-based banking workflows for four server-authorized roles:

| Role | Main responsibilities |
|---|---|
| `ADMIN` | System-wide administration, branch and staff management, financial configuration, risk/security oversight, audit and backup monitoring |
| `MANAGER` | Branch operations, approval review, reporting, customer-service oversight and operational exceptions |
| `TELLER` | Cash desk sessions, deposits, withdrawals, customer lookup and receipts |
| `CUSTOMER` | Own accounts and statements, transfer requests, beneficiaries, scheduled requests, notifications, simulated cards and customer support |

Main capabilities:

- Customer, branch, staff and account management, including an Admin → Devises & monnaies screen for creating and managing currency catalog entries.
- DZD/EUR built-in support plus an ADMIN-managed currency catalog for additional three-letter currencies (two-decimal accounting scale).
- Transfer requests, approval workflows, idempotency and a double-entry ledger. Transfers require matching account currencies; no FX conversion is implied by adding a catalog currency.
- Teller cash sessions, deposits, withdrawals and reconciliation controls.
- Statements, reports, audit history, security events and operational monitoring.
- MFA, recovery codes, session management and optional customer email PIN authentication.
- Customer in-app notifications and support conversations.
- SEREVA Advantage merchant offers, financing applications, contracts, installment schedules, servicing, statement evidence reconciliation, consent-based internal collection simulation and compensating reversals.
- Simulated virtual cards. PAN-shaped values are invalid demo data, encrypted at rest, and not accepted by payment networks; CVV is never persisted.
- PostgreSQL backup, encryption, restore and recovery utilities.

**Financial workflow boundary:** submitting a transfer request does not debit an account. An authorized approval workflow posts the balanced ledger transaction. Scheduled transfers create approval requests; they are not an independent external payment rail. Advantage collections are internal-ledger simulations based on recorded customer mandates. Signed webhook intake stores evidence only and does not settle money.

## Technology and programming languages

| Layer | Technology | Language |
|---|---|---|
| Backend API | FastAPI, Pydantic, Uvicorn, Psycopg 3 | Python 3.12 |
| Database | PostgreSQL 16 (primary); SQLite for selected tests and legacy utilities | SQL |
| Web client | React 18, TypeScript, Vite, React Router, TanStack Query, Axios, Motion | TypeScript, CSS |
| Deployment | Docker Compose, Windows PowerShell launcher, Nginx edge configuration | YAML, PowerShell, Bash |
| Tests and tooling | pytest, Python scripts, GitHub Actions | Python, YAML |

The React web client is built into static assets and served by FastAPI. The browser calls the API; it never connects directly to PostgreSQL.

## Repository layout

```text
app/                 FastAPI API, domain services, repositories, security, workers and migrations
frontend/            React + TypeScript web portal
deploy/              Nginx and optional PostgreSQL WAL configuration
scripts/             Setup, backup, restore, migration, worker and validation entry points
tests/               Backend, API, security, financial-integrity and release regression tests
docs/                Operator, architecture, database, security and QA documentation
  uml/               Editable PlantUML sources and SVG preview snapshots
  reviews/           Historical engineering review records
.github/             CI, dependency and security automation
.agents/             Maintainer/agent guidance (not runtime dependencies)
```

See [the repository structure guide](docs/PROJECT_STRUCTURE.md) for directory ownership and maintenance rules.

## Run on Windows 10/11 (Docker Desktop)

### Requirements

- Windows 10/11 with PowerShell.
- Docker Desktop using Linux containers / WSL 2.
- Internet access for the first image build.
- Host Python, Node.js and PostgreSQL are not required by the bundled Docker launcher.

### First installation

1. Extract the complete ZIP to a writable folder.
2. For a **new installation**, leave `.env` absent. The launcher creates local secrets and writes the initial administrator credentials to `FIRST_LOGIN.txt`. Store those credentials safely, then remove the plaintext note after saving them in a password manager.
3. For an **existing installation**, keep its original `.env`, backup directory and backup-encryption key whenever available. Do not replace a populated `.env` with `.env.example`. When this release folder has no `.env` but the old Docker Compose containers still exist, the launcher attempts to recover the prior Compose environment from those containers without printing secret values. If the old containers are gone and the original application/encryption keys cannot be recovered, restore the original `.env` or exact secrets from your secure secret store; the launcher intentionally refuses to generate replacement keys for an existing database.
4. Start Docker Desktop and wait for its Linux engine to become ready.
5. Run `run_windows.bat`.
6. Open the URL reported by the launcher (normally `http://127.0.0.1:8000`) and sign in with the existing administrator account for an upgrade, or with `FIRST_LOGIN.txt` for a genuinely new database.
7. To add synthetic sample records, run `run_demo_data.bat` only after the API is ready. It prepares a local `BANK_DEMO_PASSWORD`, creates `DEMO_LOGIN.txt`, then loads the versioned demo dataset transactionally. Demo data is never inserted during normal startup. See [Demo data](docs/setup/DEMO_DATA_README_EN.md) or the [Arabic Windows quick start](docs/setup/QUICK_START_WINDOWS.md).

The launcher checks database preservation, creates a pre-upgrade backup, starts PostgreSQL and the API, waits for readiness, and opens the web portal. Demo records are **not** loaded automatically.

### Safe stop

```powershell
docker compose stop bankservices postgres
```

Never use `docker compose down -v`, `docker volume rm`, `docker volume prune`, `DROP DATABASE`, or database reset commands for routine stops or upgrades. Do not run `run_demo_data.bat` against an existing database unless you intentionally want synthetic data and have confirmed the target database.

## Development quick start

### Backend

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m compileall -q app scripts tests
python -m pytest -q
```

PostgreSQL integration tests require a **disposable test database** and the explicit DDL safety flag documented in `tests/conftest.py`. Never point test configuration at an operator database.

### Web client

```powershell
cd frontend
npm install
npm run build
```

The build runs TypeScript type-checking before Vite emits the production bundle into `app/static/react/`. Use `npm ci` when a reviewed `package-lock.json` is available. This source archive does not currently include committed npm lockfiles; see [client dependency recovery](docs/setup/CLIENT_DEPENDENCY_RECOVERY_EN.md).

## Documentation

Start with the [documentation index](docs/README.md):

- [System architecture](docs/ARCHITECTURE.md)
- [Database schema and migrations](docs/DATABASE_SCHEMA.md)
- [Security model and operational boundaries](docs/SECURITY_MODEL.md)
- [Deployment and operations](docs/setup/DEPLOYMENT.md)
- [Authentication setup](docs/setup/AUTHENTICATION_SETUP_EN.md)
- [Windows quick start (Arabic)](docs/setup/QUICK_START_WINDOWS.md)
- [UML diagrams](docs/uml/README.md)
- [Engineering review and verification reports](docs/reviews/README.md)

## License

No license file is included in this repository snapshot. Obtain the project owner's permission before redistribution or commercial use.

## Additional currencies

An ADMIN can create a currency from **Administration → Devises & monnaies**. Enter a unique three-letter uppercase code, display name and symbol. New currencies become selectable for new accounts, cash sessions, reports and supported currency-scoped controls. The ledger currently stores two decimal places only. Currency creation does not create exchange rates or permit cross-currency transfers. Existing account currency remains immutable. SEREVA Advantage remains DZD-only, and custom-currency periodic interest/fees require explicit `BANK_<CODE>_ANNUAL_INTEREST_BPS` / `BANK_<CODE>_CURRENT_ACCOUNT_MONTHLY_FEE_CENTS` configuration. See [`docs/setup/CURRENCY_MANAGEMENT.md`](docs/setup/CURRENCY_MANAGEMENT.md).
