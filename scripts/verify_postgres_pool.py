"""Exercise the live PostgreSQL connection pool with concurrent read-only probes.

Run from the repository root after configuring DATABASE_URL in .env:
    python scripts/verify_postgres_pool.py --requests 40 --workers 8
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.database import DB_BACKEND, close_pool, managed_connection, open_pool, pool_stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify the BankServices PostgreSQL connection pool")
    parser.add_argument("--requests", type=int, default=40, help="Number of read-only probes (1..500)")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent workers (1..50)")
    args = parser.parse_args()
    if not 1 <= args.requests <= 500 or not 1 <= args.workers <= 50:
        parser.error("requests must be 1..500 and workers must be 1..50")
    if DB_BACKEND != "postgresql":
        parser.error("DATABASE_URL must use PostgreSQL for this verification")

    def probe() -> tuple[int, str]:
        with managed_connection() as con:
            row = con.execute(
                "SELECT pg_backend_pid() AS pid, current_database() AS database_name, pg_sleep(?)",
                (0.025,),
            ).fetchone()
            return int(row["pid"]), str(row["database_name"])

    try:
        open_pool()
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            results = list(executor.map(lambda _: probe(), range(args.requests)))
        pids = {pid for pid, _ in results}
        database_names = {name for _, name in results}
        stats = pool_stats()
        if len(database_names) != 1:
            raise RuntimeError("Concurrent probes reached inconsistent database names")
        if stats["pool_size"] > int(os.getenv("BANK_DB_POOL_MAX", "10")):
            raise RuntimeError("Observed pool size exceeded BANK_DB_POOL_MAX")
        print("PostgreSQL pool verification: PASS")
        print(f"Database: {next(iter(database_names))}")
        print(f"Successful probes: {len(results)} / {args.requests}")
        print(f"Distinct PostgreSQL backend processes observed: {len(pids)}")
        print(f"Pool counters: {stats}")
        return 0
    finally:
        close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
