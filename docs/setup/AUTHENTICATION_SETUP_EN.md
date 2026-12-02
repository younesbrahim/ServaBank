# Authentication setup

SEREVA uses local username/password authentication for staff and customer accounts. Accounts are created and activated by the bank administrator; there is no public self-registration.

## Password and MFA sign-in

1. Open the local SEREVA address.
2. Enter the username and password created by the administrator.
3. If MFA is enabled, enter the current six-digit authenticator code or an unused recovery code.
4. Staff roles continue to use this sign-in flow.

## Optional customer email PIN

Customer email PIN sign-in is optional and appears only when SMTP is fully configured. Add the owner-issued values to the local `.env` file:

```dotenv
BANK_SMTP_HOST=
BANK_SMTP_PORT=587
BANK_SMTP_USERNAME=
BANK_SMTP_PASSWORD=
BANK_SMTP_SSL=false
BANK_SMTP_TIMEOUT=8
BANK_EMAIL_FROM=
BANK_EMAIL_PIN_IP_HOURLY_LIMIT=20
```

Restart SEREVA after changing `.env`. The login page discovers this capability from `/api/auth/capabilities`. The PIN is short-lived, single-use, rate-limited, and does not bypass MFA. SMTP secrets stay server-side and must never be committed or copied into a browser bundle.

## Operational notes

- Keep `.env`, SMTP credentials, bootstrap credentials, and demo credentials private.
- Use a trusted SMTP account and an authenticated transport; STARTTLS is used by default unless SSL is explicitly enabled.
- The email PIN flow does not create accounts. The email must match one unique active customer account.
- Administrators and employees must use username/password sign-in.
