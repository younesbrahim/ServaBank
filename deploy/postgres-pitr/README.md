# PostgreSQL WAL archive capture (PITR is not yet configured)

> **Important:** The optional Compose override in this directory enables PostgreSQL WAL
> archive capture only. It does **not** provide a complete point-in-time recovery (PITR)
> solution and must not be represented as one.

## What the current override does

- Mounts a dedicated host directory at `/wal_archive` in the PostgreSQL container.
- Sets `wal_level=replica`, `archive_mode=on`, and `archive_timeout=300`.
- Uses an archive command that copies completed WAL/history files without replacing a
  different existing file.
- Leaves the default Compose deployment unchanged unless the operator explicitly adds
  this override.

The separate `scripts/replicate_wal_archive.py` utility can copy completed WAL files to
an independent destination and verify their SHA-256 receipts. Its verification result
means **inventory integrity only**; it does not prove WAL continuity or recoverability.

## What is missing for actual PITR

A complete PITR implementation still needs all of the following, designed and tested
for the exact PostgreSQL version and deployment: 

1. A physical base-backup process (for example, a controlled `pg_basebackup` workflow)
   with retention, checksums, metadata, and off-site replication. The application's
   `pg_dump` custom-format backups are logical backups and are not PITR base backups.
2. A secured and tested `restore_command` that retrieves the required archived WAL files
   from the recovery archive.
3. Recovery configuration and an explicit recovery target policy (time, transaction,
   or restore point), including timeline handling.
4. A documented isolated recovery procedure that restores a physical base backup,
   replays WAL, verifies database/application integrity, and records the achieved
   recovery point.
5. Monitoring for archive-command failures, WAL archive lag, missing segments, storage
   exhaustion, base-backup age, and successful recovery drills.
6. A tested retention policy that never removes WAL still required by any retained base
   backup or recovery target.

Until those items exist and a real PostgreSQL recovery drill passes, treat the current
feature as **WAL archive capture + file replication**, not PITR. Continue to use the
existing logical backup, encryption, checksum, and isolated restore-drill workflow for
logical backup recovery.

## Safe operator checks

- Do not enable the override on the live operator database as an experiment.
- Configure the archive directory on a separate persistent disk/share with restricted
  write access and enough free space.
- Confirm PostgreSQL reports `archive_mode=on`, `wal_level=replica`, and a non-empty
  `archive_command` after restart.
- Inspect PostgreSQL logs for repeated archive-command failures.
- Run WAL replication and `--verify-only` against test data first. A successful inventory
  verification is not a restore test.
- Never delete archived WAL files manually without a retention design tied to physical
  base backups and recovery requirements.
