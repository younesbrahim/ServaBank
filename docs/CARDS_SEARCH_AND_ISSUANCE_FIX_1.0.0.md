# SEREVA BANK 1.0.0 — My Cards Fix

## Problem addressed

The customer card creation screen reused the general `/api/accounts` search endpoint. That endpoint is shared by staff and customer workflows and returns a broader account representation than the card workflow needs. The card picker now uses a dedicated customer-scoped endpoint.

## Changes

- Added `GET /api/customer/cards/eligible-accounts` for authenticated customers only.
- The endpoint restricts results to the authenticated customer's own active accounts and active customer profile.
- Accounts with an existing active virtual card are excluded server-side, not only hidden in the browser.
- Search supports account number, customer's first/last name, and customer number; results are capped at 50 (the UI requests 20).
- Updated `frontend/src/pages/Cards.tsx` to use the dedicated endpoint for the “Search active accounts…” picker.
- Changed card-issuance race handling to catch the configured database driver's integrity exception for both SQLite and PostgreSQL, returning HTTP 409 instead of an unhandled server error when an active-card uniqueness race occurs.
- The card PAN remains encrypted at rest, CVV is not stored, and card creation still validates account ownership and ACTIVE status inside the write transaction.

## Verification

- Python `compileall` for `app`: PASS.
- Static card-flow assertions (customer-only route, active account/profile filter, server-side active-card exclusion, frontend endpoint binding, cross-driver integrity exception): PASS.
- `tsc --noEmit` could not complete because this source archive has no installed `node_modules`; TypeScript reports missing React, React Router and TanStack Query modules. This is an environment/dependency limitation, not a successful frontend build.
- Docker/PostgreSQL runtime integration and browser acceptance tests were not available here and are not claimed.

## Safety boundary

No database schema or migration was changed. No account balance, ledger, transaction, existing card, secret, `.env`, or Docker volume was modified. SEREVA virtual cards remain simulated demo objects, not payment cards.
