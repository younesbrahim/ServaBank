# Security model and operational boundaries

## Trust boundaries

- FastAPI is the authorization and financial posting boundary.
- The React browser client is untrusted; it does not choose roles or access PostgreSQL directly.
- Customer records, accounts, transactions, statements, cards and support threads are scoped to the authenticated principal.
- Staff access is role- and branch-scoped; `ADMIN` has system-wide privileges.
- The Advantage collection worker uses server-side credentials. Secrets must never enter frontend bundles or logs.

## Authentication and sessions

- Passwords are stored as password hashes, not plaintext.
- MFA/TOTP, one-time recovery codes, session expiry/revocation and login throttling are implemented.
- Email PIN challenges are short-lived, single-use, attempt-limited and do not bypass MFA.
- Sensitive card reveal requires password re-authentication and fresh TOTP when MFA is enabled.

## Financial integrity

- Monetary amounts use integer cents, never binary floating point.
- Money-changing operations use database transactions, idempotency and concurrency controls.
- Posted transactions require balanced debit and credit ledger entries; ledger entries and audit evidence are append-only.
- A transfer request is not a debit. Approval/posting is a separate authorized workflow.
- Advantage collection requires a recorded customer mandate and reuses the internal ledger; failed attempts must not debit accounts. Reversals are compensating operations, not edits to original repayments.
- External payment rails, settlement and external payment scheduling are not implemented. Generic webhook intake stores signed evidence only.
- Transfer approval uses a maker-checker rule: the requester cannot review their own request. This is not a universal dual-control workflow for every administrative or financing action.

## Sensitive data and cryptography

- Keep `.env`, bootstrap credentials, private keys, database files, backups and logs out of release archives and source control.
- Keep `BANKSERVICES_SECRET`, backup-encryption keys, SMTP credentials and collection worker tokens server-side.
- Simulated PAN data is encrypted at rest; CVV is never persisted. Simulated PAN values intentionally fail the Luhn check and are not payment credentials.
- Backup encryption uses authenticated encryption when enabled. Keep an offline recovery copy of the encryption key separate from the backup volume.

## Deployment controls

- Keep PostgreSQL on the private Compose network; expose only the API to intended clients.
- Restrict LAN ingress with host firewall rules and `BANK_ALLOWED_HOSTS`; never expose PostgreSQL to client devices.
- Public deployment requires HTTPS, verified PostgreSQL TLS (`sslmode=verify-full`), trusted proxy CIDRs, managed secrets, protected backups, monitoring and an independently rehearsed restore process.
- Readiness and liveness probes have different purposes; do not treat a live process as proof that the database is ready.
- Never run restore drills, destructive schema validation, load simulations or unreviewed migrations against a live operator database.

## Residual limitations

The project is a simulator, not a licensed financial institution or a certified fraud/AML system. Security controls in source code do not replace independent penetration testing, jurisdiction-specific legal review, provider certification, incident response, key ceremonies or production operations acceptance.


## Standards and interoperability references

The project uses OWASP secure-development guidance and considers PCI DSS concepts when protecting simulated card data. ISO 20022 appears only as a draft-message / schema interoperability concept in the integration layer. These references do not mean the application is audited, certified, PCI-compliant or connected to payment networks. It does not send or receive external payment messages, and it has no external settlement rail.
