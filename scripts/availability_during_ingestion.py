"""Verify that the online query path stays available during ingestion.

Starts a forced re-index of /data/sample, then continuously queries the gateway
until the job finishes, recording status codes and latency.

    python scripts/availability_during_ingestion.py
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

BASE = os.getenv("GATEWAY_URL", "http://localhost:8080").rstrip("/")
QUESTION = "Does motor insurance cover damage caused by flooding?"
OUTPUT = Path("load-testing/results/availability_during_ingestion.json")


def main() -> int:
    submission = httpx.post(
        f"{BASE}/reindex",
        json={"path": "/data/sample", "force": True, "recursive": True},
        timeout=30,
    )
    submission.raise_for_status()
    job_id = submission.json()["job_id"]
    print(f"Re-index job {job_id} started; querying online path...")

    latencies: list[float] = []
    statuses: dict[str, int] = {}
    errors = 0
    job_status = "unknown"
    started = time.perf_counter()

    with httpx.Client(timeout=60.0) as client:
        while time.perf_counter() - started < 120:
            query_started = time.perf_counter()
            try:
                response = client.post(
                    f"{BASE}/query",
                    json={"question": QUESTION, "use_cache": False},
                )
                latency = (time.perf_counter() - query_started) * 1000
                latencies.append(latency)
                key = str(response.status_code)
                statuses[key] = statuses.get(key, 0) + 1
                if response.status_code != 200:
                    errors += 1
            except Exception:  # noqa: BLE001
                errors += 1
                statuses["exception"] = statuses.get("exception", 0) + 1

            try:
                job_status = client.get(f"{BASE}/jobs/{job_id}", timeout=10).json().get("status", "unknown")
            except Exception:  # noqa: BLE001
                job_status = "unknown"
            if job_status in {"completed", "completed_with_errors", "failed"} and len(latencies) >= 5:
                break
            time.sleep(0.4)

    latencies.sort()
    result = {
        "job_id": job_id,
        "job_status": job_status,
        "queries_during_job": len(latencies),
        "status_codes": statuses,
        "errors": errors,
        "error_rate": round(errors / len(latencies), 4) if latencies else 1.0,
        "avg_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p95_ms": round(latencies[int(len(latencies) * 0.95) - 1], 2) if latencies else 0.0,
        "duration_s": round(time.perf_counter() - started, 2),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"Saved {OUTPUT}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
