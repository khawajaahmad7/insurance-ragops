"""Service-to-service HTTP client with DNS load balancing and bounded retries.

Docker Compose gives a scaled service several A records.  We resolve the
service name ourselves, round-robin across the container IPs and temporarily
eject endpoints that fail ("passive health checking").
"""

from __future__ import annotations

import asyncio
import random
import socket
import time

import httpx

from . import logging as ragops_logging
from .metrics import DEPENDENCY_LATENCY, DEPENDENCY_REQUESTS

SERVICE_PORTS: dict[str, int] = {
    "embedding": 8001,
    "retrieval": 8002,
    "generation": 8003,
    "ingestion-api": 8004,
}

logger = ragops_logging.get_logger("http")


class DependencyError(Exception):
    """A downstream service answered with a non-retryable error."""


class DependencyUnavailable(DependencyError):
    """A downstream service could not be reached after all retries."""


class _TargetPool:
    def __init__(self, service: str, port: int, cooldown_s: float = 5.0, ttl_s: float = 15.0):
        self.service = service
        self.port = port
        self.cooldown_s = cooldown_s
        self.ttl_s = ttl_s
        self._targets: list[str] = []
        self._failed_until: dict[str, float] = {}
        self._resolved_at = 0.0
        self._index = 0
        self._lock = asyncio.Lock()

    async def _resolve(self) -> list[str]:
        try:
            infos = await asyncio.to_thread(
                socket.getaddrinfo,
                self.service,
                self.port,
                socket.AF_INET,
                socket.SOCK_STREAM,
            )
            targets = []
            for info in infos:
                ip = info[4][0]
                target = f"http://{ip}:{self.port}"
                if target not in targets:
                    targets.append(target)
            if targets:
                return targets
        except OSError as exc:
            logger.warning("dns_resolution_failed", service=self.service, error=str(exc))
        return [f"http://{self.service}:{self.port}"]

    async def ordered_targets(self) -> list[str]:
        async with self._lock:
            now = time.monotonic()
            if not self._targets or now - self._resolved_at > self.ttl_s:
                self._targets = await self._resolve()
                self._resolved_at = now
            healthy = [t for t in self._targets if self._failed_until.get(t, 0) <= now]
            pool = healthy or list(self._targets)
            if not pool:
                return []
            start = self._index % len(pool)
            self._index += 1
            return pool[start:] + pool[:start]

    def mark_failure(self, target: str) -> None:
        self._failed_until[target] = time.monotonic() + self.cooldown_s

    def mark_success(self, target: str) -> None:
        self._failed_until.pop(target, None)


_POOLS: dict[tuple[str, int], _TargetPool] = {}
_CLIENT: httpx.AsyncClient | None = None


def _pool(service: str, port: int) -> _TargetPool:
    key = (service, port)
    if key not in _POOLS:
        _POOLS[key] = _TargetPool(service, port)
    return _POOLS[key]


def _client() -> httpx.AsyncClient:
    global _CLIENT
    if _CLIENT is None or _CLIENT.is_closed:
        _CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(max_connections=256, max_keepalive_connections=64),
        )
    return _CLIENT


async def close_client() -> None:
    global _CLIENT
    if _CLIENT is not None and not _CLIENT.is_closed:
        await _CLIENT.aclose()
    _CLIENT = None


async def request(
    service: str,
    path: str,
    *,
    method: str = "POST",
    json: object | None = None,
    params: dict | None = None,
    timeout: float | None = None,
    retries: int = 3,
    source: str = "unknown",
) -> httpx.Response:
    port = SERVICE_PORTS[service]
    pool = _pool(service, port)
    last_error: Exception | None = None
    attempts = max(0, retries) + 1

    for attempt in range(attempts):
        targets = await pool.ordered_targets()
        if not targets:
            raise DependencyUnavailable(f"no endpoints available for {service}")
        target = targets[attempt % len(targets)]
        started = time.perf_counter()
        try:
            headers = {"X-Forwarded-Service": source}
            request_id = ragops_logging.current_request_id()
            if request_id:
                headers["X-Request-ID"] = request_id
            response = await _client().request(
                method,
                f"{target}{path}",
                json=json,
                params=params,
                timeout=timeout or 30.0,
                headers=headers,
            )
        except (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.ReadTimeout,
            httpx.WriteTimeout,
            httpx.RemoteProtocolError,
            httpx.PoolTimeout,
        ) as exc:
            pool.mark_failure(target)
            DEPENDENCY_REQUESTS.labels(source, service, "unavailable").inc()
            DEPENDENCY_LATENCY.labels(source, service).observe(time.perf_counter() - started)
            last_error = exc
            logger.warning(
                "dependency_unreachable",
                target=service,
                attempt=attempt + 1,
                error=type(exc).__name__,
            )
            await asyncio.sleep(min(0.25 * (2**attempt), 2.0) + random.uniform(0, 0.1))
            continue

        DEPENDENCY_LATENCY.labels(source, service).observe(time.perf_counter() - started)

        if response.status_code >= 500 or response.status_code == 429:
            pool.mark_failure(target)
            DEPENDENCY_REQUESTS.labels(source, service, str(response.status_code)).inc()
            last_error = DependencyUnavailable(
                f"{service} returned {response.status_code}: {response.text[:200]}"
            )
            retry_after = response.headers.get("retry-after")
            delay = min(0.25 * (2**attempt), 2.0)
            if retry_after and retry_after.isdigit():
                delay = min(float(retry_after), 5.0)
            logger.warning(
                "dependency_retryable_status",
                target=service,
                status=response.status_code,
                attempt=attempt + 1,
            )
            await asyncio.sleep(delay + random.uniform(0, 0.1))
            continue

        if response.status_code >= 400:
            DEPENDENCY_REQUESTS.labels(source, service, str(response.status_code)).inc()
            raise DependencyError(
                f"{service} returned {response.status_code}: {response.text[:300]}"
            )

        pool.mark_success(target)
        DEPENDENCY_REQUESTS.labels(source, service, str(response.status_code)).inc()
        return response

    raise DependencyUnavailable(f"{service} unavailable after {attempts} attempts: {last_error}")


async def request_json(
    service: str,
    path: str,
    *,
    method: str = "POST",
    json: object | None = None,
    params: dict | None = None,
    timeout: float | None = None,
    retries: int = 3,
    source: str = "unknown",
):
    response = await request(
        service,
        path,
        method=method,
        json=json,
        params=params,
        timeout=timeout,
        retries=retries,
        source=source,
    )
    try:
        return response.json()
    except ValueError as exc:
        raise DependencyError(f"{service} returned invalid JSON") from exc
