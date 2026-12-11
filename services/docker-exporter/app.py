"""Per-container CPU/memory exporter backed by the Docker Engine API.

cAdvisor cannot read Docker Desktop's overlay layer metadata, so this small
exporter reads `docker stats` from the mounted Docker socket and exposes the
values with Compose service labels.  It is platform independent and keeps the
"CPU and memory per service" requirement working on Docker Desktop and Linux.
"""

from __future__ import annotations

import logging
import os
import signal
import time
from concurrent.futures import ThreadPoolExecutor

import docker
from prometheus_client import Counter, Gauge, start_http_server

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
INTERVAL_S = float(os.getenv("EXPORTER_INTERVAL_S", "10"))
PORT = int(os.getenv("EXPORTER_PORT", "9101"))

logging.basicConfig(
    level=LOG_LEVEL,
    format='{"timestamp":"%(asctime)s","level":"%(levelname)s","service":"docker-exporter","message":"%(message)s"}',
)
logger = logging.getLogger("docker-exporter")

CPU_PERCENT = Gauge(
    "ragops_container_cpu_percent",
    "Container CPU usage in percent (100 = one full core)",
    ["compose_service", "container", "compose_project"],
)
MEMORY_BYTES = Gauge(
    "ragops_container_memory_bytes",
    "Container memory working set in bytes",
    ["compose_service", "container", "compose_project"],
)
MEMORY_LIMIT = Gauge(
    "ragops_container_memory_limit_bytes",
    "Container memory limit in bytes",
    ["compose_service", "container", "compose_project"],
)
EXPORTER_UP = Gauge("ragops_container_exporter_up", "1 when the last Docker stats scrape succeeded")
LAST_SCRAPE = Gauge(
    "ragops_container_exporter_last_scrape_timestamp_seconds",
    "Unix timestamp of the last successful scrape",
)
SCRAPE_ERRORS = Counter("ragops_container_exporter_errors_total", "Errors while scraping Docker stats")

_STOP = False
_CURRENT: dict[str, set[tuple[str, str, str]]] = {"cpu": set(), "memory": set(), "limit": set()}


def _cpu_percent(stats: dict) -> float:
    cpu = stats.get("cpu_stats") or {}
    previous = stats.get("precpu_stats") or {}
    total = (cpu.get("cpu_usage") or {}).get("total_usage", 0)
    previous_total = (previous.get("cpu_usage") or {}).get("total_usage", 0)
    system = cpu.get("system_cpu_usage", 0)
    previous_system = previous.get("system_cpu_usage", 0)
    delta_cpu = total - previous_total
    delta_system = system - previous_system
    online = cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
    if delta_system <= 0 or delta_cpu < 0:
        return 0.0
    return (delta_cpu / delta_system) * online * 100.0


def _serialise_container(container) -> tuple[str, str, str, float, float, float]:
    labels = container.labels or {}
    service = labels.get("com.docker.compose.service", container.name)
    project = labels.get("com.docker.compose.project", "unknown")
    stats = container.stats(stream=False)
    cpu = _cpu_percent(stats)
    memory_stats = stats.get("memory_stats") or {}
    raw_usage = float(memory_stats.get("usage", 0) or 0)
    detail = memory_stats.get("stats") or {}
    inactive = float(detail.get("inactive_file") or detail.get("total_inactive_file") or 0)
    usage = max(0.0, raw_usage - inactive)
    limit = float(memory_stats.get("limit", 0) or 0)
    return service, container.name, project, cpu, usage, limit


def scrape(client: docker.DockerClient) -> None:
    containers = client.containers.list()
    current = {"cpu": set(), "memory": set(), "limit": set()}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_serialise_container, container) for container in containers]
        for future in futures:
            try:
                service, name, project, cpu, memory, limit = future.result()
            except Exception as exc:  # noqa: BLE001
                SCRAPE_ERRORS.inc()
                logger.warning("container_stats_failed error=%s", type(exc).__name__)
                continue
            labels = (service, name, project)
            CPU_PERCENT.labels(*labels).set(round(cpu, 4))
            MEMORY_BYTES.labels(*labels).set(memory)
            MEMORY_LIMIT.labels(*labels).set(limit)
            current["cpu"].add(labels)
            current["memory"].add(labels)
            current["limit"].add(labels)

    # Remove series for containers that disappeared without ever exposing an
    # empty metric set to Prometheus (calling Gauge.clear() first can make a
    # scrape sample only a partial set).
    for labels in _CURRENT["cpu"] - current["cpu"]:
        CPU_PERCENT.remove(*labels)
    for labels in _CURRENT["memory"] - current["memory"]:
        MEMORY_BYTES.remove(*labels)
    for labels in _CURRENT["limit"] - current["limit"]:
        MEMORY_LIMIT.remove(*labels)
    _CURRENT.update(current)

    LAST_SCRAPE.set(time.time())
    EXPORTER_UP.set(1)


def _handle_signal(signum, _frame):  # noqa: ANN001
    global _STOP
    logger.info("shutdown_signal signal=%s", signum)
    _STOP = True


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    start_http_server(PORT)
    logger.info("exporter_started interval=%s port=%s", INTERVAL_S, PORT)

    try:
        client = docker.from_env()
        client.ping()
    except Exception as exc:  # noqa: BLE001
        EXPORTER_UP.set(0)
        logger.error("docker_socket_unavailable error=%s", type(exc).__name__)
        raise SystemExit(1) from exc

    while not _STOP:
        try:
            scrape(client)
        except Exception as exc:  # noqa: BLE001
            EXPORTER_UP.set(0)
            SCRAPE_ERRORS.inc()
            logger.error("scrape_failed error=%s", type(exc).__name__)
        time.sleep(INTERVAL_S)

    client.close()
    logger.info("exporter_stopped")


if __name__ == "__main__":
    main()
