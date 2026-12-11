"""Standalone ingestion worker.  Scale with `--scale ingestion-worker=N`."""

from __future__ import annotations

import asyncio
import signal

from common import qdrant_store as store
from common.cache import get_cache
from common.config import get_settings
from common.http import close_client
from common.logging import bind_request, clear_request, configure_logging, get_logger
from prometheus_client import start_http_server

from .pipeline import IngestionPipeline, process_job

settings = get_settings()
SERVICE = "ingestion-worker"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)


async def _ensure_collection(attempts: int = 30) -> None:
    for attempt in range(1, attempts + 1):
        try:
            await store.ensure_collection(settings)
            logger.info("qdrant_collection_ready", collection=settings.qdrant_collection)
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("waiting_for_qdrant", attempt=attempt, error=type(exc).__name__)
            await asyncio.sleep(min(2 * attempt, 10))


async def main() -> None:
    start_http_server(8005)
    cache = get_cache()
    pipeline = IngestionPipeline(settings, cache)
    await _ensure_collection()

    stop = asyncio.Event()

    def _handle(signum, _frame):
        logger.info("shutdown_signal", signal=signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)

    logger.info("worker_started", queue=settings.ingest_queue)
    while not stop.is_set():
        try:
            job = await asyncio.wait_for(cache.brpop_json(settings.ingest_queue, timeout=3), timeout=10)
        except TimeoutError:
            # Avoid a tight loop if Redis is slow/unavailable.
            await asyncio.sleep(0.5)
            continue
        if not job:
            await asyncio.sleep(0.5)
            continue
        bind_request(job.get("job_id", "unknown"))
        try:
            await process_job(pipeline, cache, job)
        except Exception as exc:  # noqa: BLE001 - never let a bad job kill the worker
            logger.error("job_processing_crashed", error=type(exc).__name__, detail=str(exc))
        finally:
            clear_request()

    await cache.close()
    await store.close_client()
    await close_client()
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
