"""Warm the gateway answer cache with the assignment's sample questions.

Run after the stack is up and the LLM provider is configured:
    python scripts/warm_cache.py
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

BASE = os.getenv("GATEWAY_URL", "http://localhost:8080").rstrip("/")
QUESTIONS = [
    "What risks are covered under the motor insurance policy?",
    "What are the major exclusions under the home insurance policy?",
    "Does international travel insurance cover medical emergencies?",
    "What documents are required to submit a motor insurance claim?",
    "Does motor insurance cover damage caused by flooding?",
    "What is the difference between domestic and international travel insurance coverage?",
    "Under what circumstances can an insurance claim be rejected?",
    "Does home insurance cover theft? What conditions apply?",
    "What is the price of Bitcoin today?",
    "Does travel insurance cover damage to a spacecraft?",
]
OUTPUT = Path("load-testing/results/cache_warm.json")


def main() -> int:
    results = []
    with httpx.Client(timeout=240.0) as client:
        for question in QUESTIONS:
            started = time.perf_counter()
            try:
                response = client.post(
                    f"{BASE}/query",
                    json={"question": question, "use_cache": True, "top_k": 5},
                )
                latency = round((time.perf_counter() - started) * 1000, 2)
                body = response.json()
                row = {
                    "question": question,
                    "status": response.status_code,
                    "latency_ms": latency,
                    "abstained": body.get("abstained"),
                    "model": body.get("model"),
                    "cached": body.get("cached"),
                    "citations": len(body.get("citations", [])),
                }
            except Exception as exc:  # noqa: BLE001
                row = {"question": question, "error": f"{type(exc).__name__}: {exc}"}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {OUTPUT}")
    return 0 if all(item.get("status") == 200 for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
