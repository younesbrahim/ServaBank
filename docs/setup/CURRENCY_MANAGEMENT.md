# Admin-managed currency catalog

## Create a currency

1. Sign in as an `ADMIN` user.
2. Open **Administration → Devises & monnaies**.
3. Choose **Ajouter une devise**.
4. Enter a unique three-letter uppercase code, a display name and a symbol.
5. Create the currency. The API records an audit event and makes the currency available in supported selectors. Its configured symbol is registered for monetary formatting across authenticated screens.

Only the ADMIN role can read or mutate the management catalog. Other signed-in roles may read the active list used to populate account/cash/report selectors, but cannot create, activate or deactivate catalog entries.

## Supported behavior and limitations

- DZD and EUR are built-in and cannot be deactivated.
- Custom currencies are supported for new accounts, same-currency transfers, cash sessions, reports and currency-scoped transfer limits.
- The configured symbol is used when formatting amounts after the authenticated currency catalog loads; the three-letter code remains the canonical currency identifier in APIs, storage and audit records.
- The existing accounting model stores integer hundredths. The management API therefore fixes `minor_units=2`; it does not claim support for zero- or three-decimal accounting.
- An account's currency cannot be changed after opening. Existing balances and historical transactions are never converted.
- Cross-currency transfers are rejected. Creating a currency does not create an exchange rate or FX workflow.
- A currency referenced by financial or customer workflow records cannot be deactivated. Currency records cannot be physically deleted.
- SEREVA Advantage financing and collections remain DZD-only.
- DZD uses the existing global periodic-interest/fee defaults. EUR retains its existing specific behavior. Other currencies are skipped by periodic interest/fee jobs until explicit per-currency policy variables are configured, for example:

```dotenv
BANK_USD_ANNUAL_INTEREST_BPS=0
BANK_USD_CURRENT_ACCOUNT_MONTHLY_FEE_CENTS=0
```

Values are integer basis points and integer cents, respectively. Keep secrets and local `.env` files outside release archives. Configure only policies approved by the operator.

## Database and API

Migration 20 creates the `currencies` table and adds catalog-backed safeguards. SQLite uses catalog triggers; PostgreSQL uses foreign keys, active-currency triggers and row locking to serialize new references against deactivation. The management endpoints are:

- `GET /api/currencies` — active currency list for authenticated selectors.
- `GET /api/admin/currencies` — full catalog and usage counts; ADMIN only.
- `POST /api/admin/currencies` — create; ADMIN only.
- `PATCH /api/admin/currencies/{currency_code}/status` — activate/deactivate unused custom currency; ADMIN only.

Never edit an operator database manually to add a currency. Back up and rehearse schema upgrades on a restored staging copy before production-like use.
