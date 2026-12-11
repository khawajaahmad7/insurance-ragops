"""Closed-loop benchmark used to compare 1/2/4 service replicas.

It drives the gateway with a fixed number of concurrent virtual users for a
fixed duration and reports throughput, latency percentiles and error rate.  Use
`scripts/scale_bench.ps1` to scale Compose services between runs.

Example:
    python load-testing/bench_replicas.py --replicas 2 --concurrency 25 --duration 60
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import time
from pathlib import Path

import httpx

SERVICES = [
    "gateway",
    "embedding",
    "retrieval",
    "generation",
    "ingestion-api",
    "ingestion-worker",
    "qdrant",
    "redis",
]

QUESTIONS = [
    "What risks are covered under the motor insurance policy?",
    "What are the major exclusions under the home insurance policy?",
    "Does international travel insurance cover medical emergencies?",
    "What documents are required to submit a motor insurance claim?",
    "Does motor insurance cover damage caused by flooding?",
    "What is the difference between domestic and international travel insurance coverage?",
    "Under what circumstances can an insurance claim be rejected?",
    "Does home insurance cover theft? What conditions apply?",
    "What is the personal accident cover for the driver?",
    "What is the baggage loss limit for international travel?",
    "What is the price of Bitcoin today?",
    "What is the annual premium for a 2019 Toyota Corolla?",
]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * p
    lower, upper = math.floor(index), math.ceil(index)
    if lower == upper:
        return ordered[lower]
    weight = index - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _prom_value(prometheus_url: str, expression: str) -> float | None:
    try:
        payload = httpx.get(
            f"{prometheus_url.rstrip('/')}/api/v1/query",
            params={"query": expression},
            timeout=15,
        ).json()
        result = payload.get("data", {}).get("result", [])
        if not result:
            return None
        return float(result[0]["value"][1])
    except Exception:  # noqa: BLE001
        return None


def collect_resources(prometheus_url: str, window_s: float) -> dict[str, dict[str, float | None]]:
    window = max(10, int(window_s))
    resources: dict[str, dict[str, float | None]] = {}
    for service in SERVICES:
        cpu = _prom_value(
            prometheus_url,
            f'avg(avg_over_time(ragops_container_cpu_percent{{compose_service="{service}"}}[{window}s]))',
        )
        memory = _prom_value(
            prometheus_url,
            f'avg(avg_over_time(ragops_container_memory_bytes{{compose_service="{service}"}}[{window}s]))',
        )
        resources[service] = {
            "cpu_percent": round(cpu, 4) if cpu is not None else None,
            "memory_mb": round(memory / (1024 * 1024), 2) if memory is not None else None,
        }
    return resources


async def run(args: argparse.Namespace) -> dict:
    base_url = args.base_url.rstrip("/")
    deadline = None
    latencies: list[float] = []
    errors = 0
    requests = 0
    abstained = 0
    lock = asyncio.Lock()
    limits = httpx.Limits(max_connections=args.concurrency + 10, max_keepalive_connections=args.concurrency)

    async with httpx.AsyncClient(timeout=args.timeout, limits=limits) as client:
        async def one_request() -> None:
            nonlocal errors, requests, abstained
            payload = {"question": random.choice(QUESTIONS), "use_cache": args.use_cache}
            if args.top_k:
                payload["top_k"] = args.top_k
            started = time.perf_counter()
            try:
                response = await client.post(f"{base_url}/query", json=payload)
                latency = (time.perf_counter() - started) * 1000
                async with lock:
                    requests += 1
                    if response.status_code == 200:
                        latencies.append(latency)
                        if response.json().get("abstained"):
                            abstained += 1
                    else:
                        errors += 1
            except Exception:  # noqa: BLE001
                async with lock:
                    requests += 1
                    errors += 1

        async def worker() -> None:
            while time.perf_counter() < deadline:
                await one_request()

        # Warm-up
        for _ in range(3):
            await one_request()

        start = time.perf_counter()
        deadline = start + args.duration
        await asyncio.gather(*[worker() for _ in range(args.concurrency)])
        elapsed = time.perf_counter() - start

    resources = {}
    if args.collect_resources:
        resources = collect_resources(args.prometheus_url, elapsed + 10)

    result = {
        "replicas": args.replicas,
        "concurrency": args.concurrency,
        "duration_s": round(elapsed, 2),
        "requests": requests,
        "throughput_rps": round(requests / elapsed, 2) if elapsed else 0.0,
        "error_rate": round(errors / requests, 4) if requests else 0.0,
        "abstention_rate": round(abstained / max(1, len(latencies)), 4),
        "avg_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p50_ms": round(percentile(latencies, 0.50), 2),
        "p95_ms": round(percentile(latencies, 0.95), 2),
        "p99_ms": round(percentile(latencies, 0.99), 2),
        "failed_requests": errors,
        "resources": resources,
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--replicas", type=int, default=1, help="label for the current replica count")
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--use-cache", action="store_true")
    parser.add_argument("--collect-resources", action="store_true")
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--output", default="load-testing/results/bench.json")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"Saved {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
