"""Request observability middleware: request IDs, latency, structured logs."""

from __future__ import annotations

import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from . import logging as ragops_logging
from .metrics import HTTP_LATENCY, HTTP_REQUESTS, STAGE_ERRORS

_UUID_RE = re.compile(r"[0-9a-fA-F]{16,}")
_NUM_RE = re.compile(r"/\d+(?=/|$)")


def normalize_path(path: str) -> str:
    """Keep Prometheus label cardinality bounded."""
    path = _UUID_RE.sub("{id}", path)
    path = _NUM_RE.sub("/{id}", path)
    return path


class ObservabilityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service_name: str):
        super().__init__(app)
        self.service_name = service_name

    async def dispatch(self, request: Request, call_next):
        incoming = request.headers.get("x-request-id")
        rid = incoming if incoming and len(incoming) <= 128 else uuid.uuid4().hex
        ragops_logging.bind_request(rid)
        logger = ragops_logging.get_logger("http")

        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = rid
            response.headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - start) * 1000:.2f}"
            return response
        except Exception as exc:  # let the app's error handling produce the 500
            STAGE_ERRORS.labels(self.service_name, "http", type(exc).__name__).inc()
            logger.error("request_failed", error=type(exc).__name__, detail=str(exc))
            raise
        finally:
            duration = time.perf_counter() - start
            route = request.scope.get("route")
            path = getattr(route, "path", None) or normalize_path(request.url.path)
            method = request.method
            internal_path = path.rstrip("/") or "/"
            if internal_path not in ("/health", "/ready", "/metrics"):
                HTTP_REQUESTS.labels(self.service_name, method, path, str(status_code)).inc()
                HTTP_LATENCY.labels(self.service_name, method, path).observe(duration)
            log = logger.debug if internal_path in ("/health", "/ready", "/metrics") else logger.info
            log(
                "request_completed",
                method=method,
                path=str(request.url.path),
                status=status_code,
                duration_ms=round(duration * 1000, 2),
            )
            ragops_logging.clear_request()
