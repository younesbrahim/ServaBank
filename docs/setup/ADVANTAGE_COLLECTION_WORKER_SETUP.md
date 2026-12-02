# Advantage collection worker setup

This guide configures the optional worker that triggers the existing internal SEREVA DZD collection workflow. It does not configure a bank debit rail or external payment provider.

## 1. Configure server-side secrets

From the project root, add a unique random worker token to `.env`. For example, on Linux/macOS or Git Bash:

```bash
openssl rand -hex 32
```

Copy the generated value into `BANKSERVICES_COLLECTION_WORKER_TOKEN`. Keep the value private; do not add it to React/Vite variables, source control, screenshots, or support logs. Compose passes the same `.env` value to both the API and the worker.

Optionally set `BANK_PAYMENT_WEBHOOK_SECRET` to a different random value if you want to enable generic HMAC webhook intake. It is not a substitute for a provider-specific signing adapter.

## 2. Start the worker

```bash
docker compose --profile collections up -d --build advantage-collections-worker
```

The worker waits for the API readiness check and polls the PostgreSQL queue. The default poll interval is 30 seconds. Change `BANK_COLLECTION_WORKER_POLL_SECONDS` only within the supported range 5–3600 seconds.

Check logs:

```bash
docker compose logs -f advantage-collections-worker
```

Check that the schedule API reports `worker_token_configured=true` in the ADMIN Advantage workspace. This confirms only that the API has a sufficiently long token configured; it is not a worker heartbeat or proof that a job has run.

## 3. Enable the schedule

In the web application, sign in as ADMIN, open SEREVA Advantage, and use **Daily collection schedule**. Enable it and choose the UTC hour. The schedule is disabled by default. Each daily job is attributed to the active ADMIN who last saved the schedule.

The worker creates one daily job after the selected UTC hour and runs only the existing customer-mandated internal DZD collection handler. The customer must have an active mandate for the contract. Existing account, due-date, amount cap, balance, retry, audit and ledger checks still apply.

## 4. Stop or disable

Disable the schedule in the ADMIN workspace to stop the worker claiming queued/retryable collection jobs. Stop the process without deleting persistent data:

```bash
docker compose stop advantage-collections-worker
```

Do not use `docker compose down -v` to stop this service. The job queue and the rest of the bank database live in the PostgreSQL volume.

## 5. Webhook integration boundary

The generic endpoint is `POST /api/webhooks/payment-providers/hmac-generic` and expects `X-Provider-Signature: sha256=<hex>`, computed over the exact raw request body using `BANK_PAYMENT_WEBHOOK_SECRET`. It stores the provider event ID/type and a payload hash only. Events remain `RECEIVED`; they do not create payment transactions, confirm transfers, alter customer balances, or modify loan schedules.

No provider-specific payment processor, card scheme, bank API, direct debit, payout or settlement integration is included. Before connecting a real provider, implement and verify its signature/timestamp scheme, event schema, replay policy, external reference binding, reconciliation, reversals/chargebacks, credential rotation, failure handling and incident procedures. Do not infer a successful collection from a webhook event by itself.
