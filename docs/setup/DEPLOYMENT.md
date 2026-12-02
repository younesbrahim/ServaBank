# Deployment and operations

The Compose-managed database schema through version 21 is the current schema for this source release. Version 20 adds the ADMIN-managed currency catalog and catalog-backed currency constraints.

## Windows / Docker Compose

Use the root README for the first-install sequence. The supported bundled launcher is `run_windows.bat`; it validates configuration, checks Docker Desktop, preserves the existing PostgreSQL volume, takes a pre-upgrade backup, builds the API plus web client, waits for readiness and opens the browser.

For an existing installation, retain its original `.env`, backup directory and backup-encryption key. The `.env.example` file is a template only and must not replace a populated operator `.env`. If the release folder has no `.env` but the previous Compose containers remain, the Windows setup helper recovers the project name and the existing database/application/backup-encryption secrets from their Docker container configuration. It does not print the recovered values. If those containers are absent or the critical keys are not available, setup stops without generating replacement keys; restore the original `.env` or exact secrets from the operator's secure secret store. This protects encrypted virtual-card data and encrypted backup archives.

For an existing Docker volume, the launcher takes and verifies a pre-upgrade PostgreSQL dump before synchronizing the database role password or starting the upgraded application. If that backup cannot be created and validated, the upgrade stops. The normal launcher never deletes or recreates the PostgreSQL volume/database.

## Private LAN access

The default API bind address is `127.0.0.1`. To allow other trusted computers on the same private LAN:

1. Set `BANKSERVICES_BIND_ADDRESS` to the server PC's private LAN IPv4 address in `.env`.
2. Add the exact intended hostnames/IPs to `BANK_ALLOWED_HOSTS`.
3. Restrict inbound API traffic in Windows Defender Firewall to the trusted private subnet.
4. Keep PostgreSQL bound to loopback / the internal Compose network. Do not expose port 5432 to client devices.
5. Do not configure router port forwarding or expose the simulator to the public Internet.


## Safe stop and restart

```powershell
docker compose stop bankservices postgres
docker compose start postgres bankservices
```

Do not use `docker compose down -v`, `docker volume rm`, `docker volume prune`, `DROP DATABASE`, or reset/reseed commands for ordinary operation.

## Backups and recovery

- Keep scheduled backups enabled and monitor the backup dashboard and backup age.
- New installations enable authenticated AES-256-GCM backup encryption by default. Preserve an offline copy of the encryption key outside the backup volume and host.
- Use `scripts/backup_database.py` / `scripts/postgres_backup.py` for the documented backend-specific backup flow and `scripts/restore_database.py` for a controlled restore.
- Run `scripts/restore_drill.py` against an isolated restored copy. A successful archive checksum alone is not a restore test.
- Keep an independent copy on a separate disk or protected LAN share where policy permits.
- PostgreSQL WAL archive capture and file replication under `scripts/` and `deploy/postgres-pitr/` are optional and are not enabled by default. **They do not currently constitute complete PITR**: there is no integrated physical base-backup, `restore_command`, recovery-target workflow, or verified PostgreSQL recovery drill. See [WAL archive capture limitations](../../deploy/postgres-pitr/README.md).

Never test restore, WAL replication, migrations or destructive maintenance against the live operator database. See [database schema and migration policy](../DATABASE_SCHEMA.md).

## Optional workers

The Advantage collection worker runs as an optional Compose profile:

```powershell
docker compose --profile collections up -d --build advantage-collections-worker
```

The collection worker is optional. Keep its credentials server-side. See the [Advantage worker guide](ADVANTAGE_COLLECTION_WORKER_SETUP.md).

## Cloud deployment boundary

`compose.cloud.yaml` is a deployment template, not a complete cloud platform. Public exposure requires managed PostgreSQL with `sslmode=verify-full`, verified CA trust, HTTPS termination, exact trusted proxy CIDRs, protected secrets, firewall/WAF controls, provider backups/PITR, monitoring and a successful independent restore rehearsal. Do not treat a successful container build as production readiness.
