"""Entry point for the durable Advantage collections worker."""
from __future__ import annotations

import argparse
import json
import os

from app.workers.advantage_collections import poll_forever, run_once


def main() -> None:
    parser = argparse.ArgumentParser(description="SEREVA Advantage scheduled collections worker")
    parser.add_argument("--once", action="store_true", help="enqueue/submit at most one due job and exit")
    parser.add_argument("--poll-seconds", type=int, default=int(os.getenv("BANK_COLLECTION_WORKER_POLL_SECONDS", "30")))
    args = parser.parse_args()
    if args.once:
        result = run_once()
        safe = {key: result.get(key) for key in ("enqueued_job_id", "claimed", "submitted", "job_id")}
        response = result.get("response") or {}
        if isinstance(response, dict):
            safe["success_count"] = response.get("success_count")
            safe["failure_count"] = response.get("failure_count")
            safe["skipped_count"] = response.get("skipped_count")
        print(json.dumps(safe, sort_keys=True))
        return
    poll_forever(args.poll_seconds)


if __name__ == "__main__":
    main()
