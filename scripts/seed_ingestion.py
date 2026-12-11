"""Trigger ingestion of a folder inside the container and wait for the job.

The gateway is exposed through Traefik on http://localhost:8080 in Docker
Compose; the ingestion router handles /ingest, /jobs and /reindex paths.

Examples:
    python scripts/seed_ingestion.py --path /data/sample
    python scripts/seed_ingestion.py --path /data/sample --force
    python scripts/seed_ingestion.py --base-url http://localhost:8080 --timeout 600
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--path", default="/data/sample")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--recursive", action="store_true", default=True)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--poll", type=float, default=2.0)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    endpoint = "/reindex" if args.force else "/ingest/folder"
    body = {"path": args.path, "force": args.force, "recursive": args.recursive}
    try:
        response = httpx.post(f"{base}{endpoint}", json=body, timeout=60.0)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR submitting ingestion job: {exc}", file=sys.stderr)
        return 1

    job = response.json()
    job_id = job.get("job_id")
    print(f"Queued job {job_id} for {job.get('files')} file(s); status={job.get('status')}")

    started = time.time()
    last_status = None
    while time.time() - started < args.timeout:
        try:
            status = httpx.get(f"{base}/jobs/{job_id}", timeout=30.0).json()
        except Exception as exc:  # noqa: BLE001
            print(f"  status poll failed: {exc}")
            time.sleep(args.poll)
            continue
        current = status.get("status")
        if current != last_status:
            print(
                f"  status={current} processed={status.get('processed')}/{status.get('total')} "
                f"succeeded={status.get('succeeded')} skipped={status.get('skipped')} failed={status.get('failed')}"
            )
            last_status = current
        if current in {"completed", "completed_with_errors", "failed"}:
            print(json.dumps(status, indent=2))
            return 0 if current == "completed" else 2
        time.sleep(args.poll)

    print("Timed out waiting for ingestion job.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
