"""Durable daily collection scheduler/worker.

The worker never moves money directly. It claims a durable job and calls a private
API endpoint, which reuses the idempotent, audited Advantage collection service.
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.database import DB_BACKEND, managed_connection, transaction

JOB_LEASE_SECONDS = 180
MAX_JOB_ATTEMPTS = 5


def enqueue_due_collection_job(now: datetime | None = None) -> int | None:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Scheduler time must be timezone-aware")
    current = current.astimezone(timezone.utc)
    run_date = current.date().isoformat()
    with transaction() as con:
        schedule = con.execute(
            "SELECT enabled,run_hour_utc,scheduled_by_user_id FROM advantage_collection_schedules WHERE id=1"
        ).fetchone()
        if not schedule or not int(schedule["enabled"]) or current.hour < int(schedule["run_hour_utc"]):
            return None
        actor_id = schedule["scheduled_by_user_id"]
        if not actor_id:
            return None
        admin = con.execute(
            "SELECT id FROM users WHERE id=? AND role='ADMIN' AND active=1", (actor_id,)
        ).fetchone()
        if not admin:
            return None
        job_key = f"ADV-COL-SCHEDULED-{run_date.replace('-', '')}"
        sql = (
            "INSERT INTO advantage_collection_worker_jobs(job_type,run_date,status,idempotency_key,actor_user_id) "
            "VALUES('DAILY_COLLECTION',?,'QUEUED',?,?) "
            + ("ON CONFLICT(job_type,run_date) DO NOTHING" if DB_BACKEND == "postgresql" else "ON CONFLICT(job_type,run_date) DO NOTHING")
        )
        con.execute(sql, (run_date, job_key, actor_id))
        row = con.execute(
            "SELECT id FROM advantage_collection_worker_jobs WHERE job_type='DAILY_COLLECTION' AND run_date=?",
            (run_date,),
        ).fetchone()
        return int(row["id"]) if row else None


def claim_collection_job(now: datetime | None = None) -> dict[str, Any] | None:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Worker time must be timezone-aware")
    current = current.astimezone(timezone.utc)
    now_text = current.isoformat()
    lease_until = (current + timedelta(seconds=JOB_LEASE_SECONDS)).isoformat()
    token = secrets.token_urlsafe(36)
    with transaction() as con:
        # A killed worker's job becomes retryable after its lease expires.
        con.execute(
            "UPDATE advantage_collection_worker_jobs SET status=CASE WHEN attempts>=? THEN 'FAILED' ELSE 'RETRY' END,"
            "lease_token='',lease_expires_at=NULL,next_attempt_at=?,updated_at=CURRENT_TIMESTAMP,"
            "last_error='Worker lease expired; safe idempotent replay scheduled' "
            "WHERE status='RUNNING' AND lease_expires_at IS NOT NULL AND lease_expires_at<=?",
            (MAX_JOB_ATTEMPTS, now_text, now_text),
        )
        schedule = con.execute("SELECT enabled FROM advantage_collection_schedules WHERE id=1").fetchone()
        if not schedule or not int(schedule["enabled"]):
            return None
        lock = " FOR UPDATE SKIP LOCKED" if DB_BACKEND == "postgresql" else ""
        row = con.execute(
            "SELECT * FROM advantage_collection_worker_jobs WHERE status IN ('QUEUED','RETRY') "
            "AND (next_attempt_at IS NULL OR next_attempt_at<=?) AND attempts<? "
            "ORDER BY created_at,id LIMIT 1" + lock,
            (now_text, MAX_JOB_ATTEMPTS),
        ).fetchone()
        if not row:
            return None
        changed = con.execute(
            "UPDATE advantage_collection_worker_jobs SET status='RUNNING',attempts=attempts+1,"
            "lease_token=?,lease_expires_at=?,started_at=COALESCE(started_at,CURRENT_TIMESTAMP),"
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('QUEUED','RETRY')",
            (token, lease_until, row["id"]),
        )
        if changed.rowcount != 1:
            return None
        return {
            "id": int(row["id"]),
            "lease_token": token,
            "idempotency_key": row["idempotency_key"],
            "run_date": row["run_date"],
        }


def run_once(*, client: httpx.Client | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Enqueue today's scheduled run and submit at most one leased job."""
    base_url = os.getenv("BANKSERVICES_COLLECTION_WORKER_URL", "http://127.0.0.1:8000").strip().rstrip("/")
    token = os.getenv("BANKSERVICES_COLLECTION_WORKER_TOKEN", "").strip()
    if not base_url.startswith(("http://", "https://")):
        raise RuntimeError("BANKSERVICES_COLLECTION_WORKER_URL must be an HTTP(S) URL")
    if len(token) < 32:
        raise RuntimeError("BANKSERVICES_COLLECTION_WORKER_TOKEN must contain at least 32 characters")
    job_id = enqueue_due_collection_job(now)
    job = claim_collection_job(now)
    if not job:
        return {"enqueued_job_id": job_id, "claimed": False, "submitted": False}
    owns_client = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(45.0, connect=5.0))
    try:
        response = http.post(
            f"{base_url}/api/internal/workers/advantage-collections/{job['id']}/execute",
            headers={
                "X-Collection-Worker-Token": token,
                "X-Collection-Lease-Token": job["lease_token"],
            },
        )
        response.raise_for_status()
        return {"enqueued_job_id": job_id, "claimed": True, "submitted": True,
                "job_id": job["id"], "response": response.json()}
    finally:
        if owns_client:
            http.close()


def poll_forever(poll_seconds: int = 30) -> None:
    if not 5 <= poll_seconds <= 3600:
        raise ValueError("Poll interval must be between 5 and 3600 seconds")
    import time
    while True:
        try:
            run_once()
        except Exception as exc:
            # Avoid logging secrets, URLs, payloads or bank/customer data.
            print(f"advantage-collections-worker: {type(exc).__name__}", flush=True)
        time.sleep(poll_seconds)
