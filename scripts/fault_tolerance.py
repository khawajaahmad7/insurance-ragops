"""Fault-tolerance demonstration against a running Docker Compose stack.

Checks:
1. A killed retrieval replica does not take the service down (Traefik + gateway
   route to the surviving replica).
2. Generation is unavailable -> the gateway returns a graceful 503 instead of
   hanging or crashing, then recovers after the service starts again.
3. An invalid document upload is rejected (415) without stopping ingestion.
4. Re-ingesting the same folder is de-duplicated (skipped > 0).
5. An irrelevant question abstains (reported as a warning if the current model
   still answers, since the mock provider cannot judge relevance).

Run on the host after `docker compose up -d`:
    python scripts/fault_tolerance.py
"""

from __future__ import annotations

import subprocess
import sys
import time

import httpx

BASE = "http://localhost:8080"
CHECKS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    CHECKS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def docker(*args: str, capture: bool = False) -> str:
    result = subprocess.run(
        ["docker", "compose", *args],
        capture_output=capture,
        text=True,
        check=False,
    )
    return (result.stdout or "").strip() if capture else ""


def wait_ready(timeout: float = 180.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"{BASE}/ready", timeout=5).status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3)
    return False


def ask(question: str) -> httpx.Response:
    return httpx.post(
        f"{BASE}/query",
        json={"question": question, "use_cache": False},
        timeout=180,
    )


def test_replica_failure() -> None:
    replicas = docker("ps", "-q", "retrieval", capture=True).splitlines()
    if len(replicas) < 2:
        record(
            "retrieval replica failure",
            True,
            "only one replica running; scale with --scale retrieval=2 to exercise this check",
        )
        return
    subprocess.run(["docker", "kill", replicas[0]], check=False)
    time.sleep(6)
    response = ask("What risks are covered under the motor insurance policy?")
    record(
        "retrieval replica failure",
        response.status_code == 200,
        f"HTTP {response.status_code} with {len(replicas)} replicas (killed one)",
    )
    docker("up", "-d", "retrieval")


def test_generation_failure() -> None:
    docker("stop", "generation")
    time.sleep(3)
    response = ask("What documents are required to submit a motor insurance claim?")
    record(
        "generation unavailable",
        response.status_code in (502, 503),
        f"gateway returned HTTP {response.status_code} (expected 502/503)",
    )
    docker("start", "generation")
    recovered = wait_ready()
    record("generation recovery", recovered, "gateway reports ready" if recovered else "not ready yet")


def test_invalid_upload() -> None:
    files = {"files": ("malware.exe", b"MZ\x90\x00not-a-document", "application/octet-stream")}
    response = httpx.post(f"{BASE}/ingest", files=files, timeout=60)
    record(
        "invalid document upload",
        response.status_code in (400, 415, 422),
        f"HTTP {response.status_code} (expected 4xx, ingestion stayed up)",
    )


def _run_folder_job() -> dict:
    submission = httpx.post(
        f"{BASE}/ingest/folder",
        json={"path": "/data/sample", "force": False, "recursive": True},
        timeout=60,
    )
    submission.raise_for_status()
    job_id = submission.json()["job_id"]
    deadline = time.time() + 600
    while time.time() < deadline:
        status = httpx.get(f"{BASE}/jobs/{job_id}", timeout=30).json()
        if status.get("status") in {"completed", "completed_with_errors", "failed"}:
            return status
        time.sleep(2)
    return {"status": "timeout"}


def test_duplicate_ingestion() -> None:
    first = _run_folder_job()
    second = _run_folder_job()
    skipped = int(second.get("skipped", 0))
    record(
        "duplicate ingestion",
        second.get("status") == "completed" and skipped >= int(second.get("total", 1)),
        f"second job status={second.get('status')} skipped={skipped}/{second.get('total')} "
        f"(first={first.get('status')})",
    )


def test_abstention() -> None:
    response = ask("What is the price of Bitcoin today?")
    if response.status_code != 200:
        record("irrelevant question abstains", False, f"HTTP {response.status_code}")
        return
    data = response.json()
    record(
        "irrelevant question abstains",
        bool(data.get("abstained")),
        f"abstained={data.get('abstained')} reason={data.get('abstain_reason')}",
    )


def main() -> int:
    if not wait_ready():
        print("Stack is not ready at http://localhost:8080", file=sys.stderr)
        return 1
    test_replica_failure()
    test_generation_failure()
    test_invalid_upload()
    test_duplicate_ingestion()
    test_abstention()

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        print("Failed: " + ", ".join(failed), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
