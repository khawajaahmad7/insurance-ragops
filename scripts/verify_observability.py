"""Verify the live observability stack and print key metrics.

Run after `docker compose up -d` and some queries:
    python scripts/verify_observability.py
"""

from __future__ import annotations

import os
import time

import httpx

PROMETHEUS = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
LOKI = os.getenv("LOKI_URL", "http://localhost:3100")
GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000")
ALERTMANAGER = os.getenv("ALERTMANAGER_URL", "http://localhost:9093")
GRAFANA_USER = os.getenv("GF_SECURITY_ADMIN_USER", "admin")
GRAFANA_PASSWORD = os.getenv("GF_SECURITY_ADMIN_PASSWORD", "admin")

QUERIES = {
    "requests/s (1m)": "sum(rate(ragops_http_requests_total[1m]))",
    "p95 latency (1m)": "histogram_quantile(0.95, sum by (le) (rate(ragops_http_request_duration_seconds_bucket[1m])))",
    "5xx rate (5m)": "sum(rate(ragops_http_requests_total{status=~\"5..\"}[5m]))",
    "vectors": "max(ragops_qdrant_vectors)",
    "LLM tokens/min": "sum(rate(ragops_llm_tokens_total[1m])) * 60",
    "LLM cost USD": "sum(ragops_llm_cost_usd_total)",
    "abstentions/s": "sum(rate(ragops_abstentions_total[1m]))",
    "scrape targets up": "sum(up)",
    "container CPU series": "count(ragops_container_cpu_percent)",
    "container memory series": "count(ragops_container_memory_bytes)",
}


def prom_query(expression: str):
    response = httpx.get(f"{PROMETHEUS}/api/v1/query", params={"query": expression}, timeout=10)
    response.raise_for_status()
    payload = response.json()
    result = payload.get("data", {}).get("result", [])
    if not result:
        return None
    return result[0]["value"][1]


def main() -> int:
    print("== Prometheus ==")
    try:
        for label, expression in QUERIES.items():
            print(f"  {label:20s} {prom_query(expression)}")
        targets = httpx.get(f"{PROMETHEUS}/api/v1/targets", timeout=10).json()
        active = targets["data"]["activeTargets"]
        up = [t for t in active if t["health"] == "up"]
        print(f"  targets: {len(up)}/{len(active)} up")
        for target in up:
            print(f"    - {target['labels'].get('job')} ({target['scrapeUrl']})")
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR: {exc}")

    print("== Loki ==")
    try:
        now = time.time_ns()
        response = httpx.get(
            f"{LOKI}/loki/api/v1/query_range",
            params={
                "query": '{service=~".+"} | json',
                "start": str(now - 3600 * 10**9),
                "end": str(now),
                "limit": 3,
                "direction": "backward",
            },
            timeout=15,
        )
        response.raise_for_status()
        streams = response.json()["data"]["result"]
        count = sum(len(stream.get("values", [])) for stream in streams)
        print(f"  streams: {len(streams)}, recent lines: {count}")
        for stream in streams[:2]:
            for _, line in stream.get("values", [])[:2]:
                print(f"    {line[:180]}")
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR: {exc}")

    print("== Grafana ==")
    try:
        health = httpx.get(f"{GRAFANA}/api/health", timeout=10).json()
        print(f"  health: {health.get('database')} {health.get('version')}")
        auth = (GRAFANA_USER, GRAFANA_PASSWORD)
        datasources = httpx.get(f"{GRAFANA}/api/datasources", auth=auth, timeout=10).json()
        print(f"  datasources: {[d['name'] for d in datasources]}")
        dashboards = httpx.get(f"{GRAFANA}/api/search", params={"query": "RAGOps"}, auth=auth, timeout=10).json()
        print(f"  dashboards: {[d['title'] for d in dashboards]}")
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR: {exc}")

    print("== Alertmanager ==")
    try:
        status = httpx.get(f"{ALERTMANAGER}/api/v2/status", timeout=10)
        alerts = httpx.get(f"{ALERTMANAGER}/api/v2/alerts", timeout=10).json()
        print(f"  status HTTP {status.status_code}, firing alerts: {len(alerts)}")
        for alert in alerts[:5]:
            print(f"    - {alert.get('labels', {}).get('alertname')} ({alert.get('status', {}).get('state')})")
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
