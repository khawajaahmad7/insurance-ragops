"""Offline ingestion pipeline with de-duplication and incremental indexing."""

from __future__ import annotations

import time

from common import qdrant_store as store
from common.cache import RedisCache
from common.chunking import chunk_pages
from common.config import Settings
from common.http import DependencyError, request_json
from common.ids import chunk_point_id, doc_id_for
from common.logging import get_logger
from common.metrics import (
    INGESTION_CHUNKS,
    INGESTION_DOCS,
    INGESTION_DURATION,
    INGESTION_INFLIGHT,
    INGESTION_JOBS,
    STAGE_ERRORS,
    STAGE_LATENCY,
)
from common.schemas import DocumentResult, JobStatus

from .parsers import EmptyDocument, UnsupportedDocument, parse_file

logger = get_logger("ingestion")
JOB_TTL_S = 7 * 24 * 3600


def _make_point(point_id: str, vector: list[float], payload: dict):
    """Build a Qdrant point (isolated so tests can stub the vector store)."""
    from qdrant_client.http import models as qm

    return qm.PointStruct(id=point_id, vector=vector, payload=payload)


class IngestionPipeline:
    def __init__(self, settings: Settings, cache: RedisCache):
        self.settings = settings
        self.cache = cache

    async def ingest_file(self, path: str, force: bool = False) -> DocumentResult:
        started = time.perf_counter()
        settings = self.settings
        result = DocumentResult(path=path, status="failed")
        try:
            parsed = parse_file(path, settings.parse_extensions)
            doc_id = doc_id_for(parsed.source)
            result.doc_id = doc_id

            sha_key = f"ragops:doc:sha:{parsed.sha256}"
            doc_key = f"ragops:doc:{doc_id}"
            if not force:
                seen = await self.cache.get_json(sha_key)
                if seen:
                    INGESTION_DOCS.labels("skipped").inc()
                    return DocumentResult(
                        path=path,
                        doc_id=doc_id,
                        status="skipped",
                        reason="duplicate_sha256",
                    )
                existing = await store.find_by_sha(parsed.sha256, settings)
                if existing:
                    await self.cache.set_json(sha_key, {"doc_id": existing.get("doc_id")})
                    INGESTION_DOCS.labels("skipped").inc()
                    return DocumentResult(
                        path=path,
                        doc_id=doc_id,
                        status="skipped",
                        reason="duplicate_indexed_elsewhere",
                    )

            previous = await self.cache.get_json(doc_key)
            versioned = bool(previous and previous.get("sha256") != parsed.sha256)

            parse_start = time.perf_counter()
            pieces = chunk_pages(parsed.pages, settings.chunk_size, settings.chunk_overlap)
            STAGE_LATENCY.labels("ingestion", "chunk").observe(time.perf_counter() - parse_start)
            if not pieces:
                raise EmptyDocument("no chunks produced")

            vectors, embed_ms = await self._embed([piece.text for piece in pieces])
            STAGE_LATENCY.labels("ingestion", "embed").observe(embed_ms / 1000)

            ingested_at = time.time()
            doc_version = parsed.sha256[:12]
            points = []
            for piece, vector in zip(pieces, vectors):
                points.append(
                    _make_point(
                        chunk_point_id(doc_id, piece.index, piece.text),
                        vector,
                        {
                            "text": piece.text,
                            "doc_id": doc_id,
                            "title": parsed.title,
                            "page": piece.page,
                            "section": piece.section,
                            "source": parsed.source,
                            "chunk_index": piece.index,
                            "sha256": parsed.sha256,
                            "doc_version": doc_version,
                            "ingested_at": ingested_at,
                            "content_type": parsed.content_type,
                        },
                    )
                )

            index_start = time.perf_counter()
            if force or previous:
                await store.delete_by_doc(doc_id, settings)
            await store.upsert_points(points, settings)
            STAGE_LATENCY.labels("ingestion", "index").observe(time.perf_counter() - index_start)

            await self.cache.set_json(
                sha_key,
                {"doc_id": doc_id, "source": parsed.source, "indexed_at": ingested_at},
            )
            await self.cache.set_json(
                doc_key,
                {
                    "doc_id": doc_id,
                    "sha256": parsed.sha256,
                    "source": parsed.source,
                    "title": parsed.title,
                    "pages": len(parsed.pages),
                    "chunks": len(points),
                    "indexed_at": ingested_at,
                },
            )

            INGESTION_DOCS.labels("indexed").inc()
            INGESTION_CHUNKS.inc(len(points))
            INGESTION_DURATION.observe(time.perf_counter() - started)
            result.status = "indexed"
            result.chunks = len(points)
            result.reason = "updated" if (versioned or previous) else "new"
            logger.info(
                "document_indexed",
                doc_id=doc_id,
                source=parsed.source,
                title=parsed.title,
                chunks=len(points),
                pages=len(parsed.pages),
                reason=result.reason,
            )
            return result
        except (UnsupportedDocument, EmptyDocument, FileNotFoundError) as exc:
            INGESTION_DOCS.labels("failed").inc()
            STAGE_ERRORS.labels("ingestion", "parse", type(exc).__name__).inc()
            logger.warning("document_rejected", path=path, error=str(exc))
            result.error = str(exc)
            return result
        except DependencyError as exc:
            INGESTION_DOCS.labels("failed").inc()
            STAGE_ERRORS.labels("ingestion", "embed", "DependencyError").inc()
            logger.error("embedding_unavailable", path=path, error=str(exc))
            result.error = "embedding service unavailable"
            return result
        except Exception as exc:  # noqa: BLE001
            INGESTION_DOCS.labels("failed").inc()
            STAGE_ERRORS.labels("ingestion", "index", type(exc).__name__).inc()
            logger.error("document_ingestion_failed", path=path, error=type(exc).__name__, detail=str(exc))
            result.error = f"{type(exc).__name__}: {exc}"
            return result

    async def _embed(self, texts: list[str]) -> tuple[list[list[float]], float]:
        batch_size = max(1, self.settings.embedding_batch_size)
        vectors: list[list[float]] = []
        started = time.perf_counter()
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            payload = await request_json(
                "embedding",
                "/embed",
                json={"texts": batch, "is_query": False},
                timeout=120.0,
                retries=self.settings.http_max_retries,
                source="ingestion",
            )
            vectors.extend(payload["vectors"])
        if len(vectors) != len(texts):
            raise RuntimeError("embedding count mismatch")
        return vectors, (time.perf_counter() - started) * 1000


# ---------------------------------------------------------------------------
# Job helpers (Redis is the queue + job store)
# ---------------------------------------------------------------------------
def job_key(job_id: str) -> str:
    return f"ragops:job:{job_id}"


async def create_job(cache: RedisCache, paths: list[str], force: bool, job_id: str) -> JobStatus:
    now = time.time()
    state = JobStatus(
        job_id=job_id,
        status="queued",
        total=len(paths),
        created_at=now,
        updated_at=now,
    ).model_dump()
    state["paths"] = paths
    state["force"] = force
    await cache.hset_json(job_key(job_id), state, JOB_TTL_S)
    return JobStatus(**{k: v for k, v in state.items() if k in JobStatus.model_fields})


async def enqueue_job(
    cache: RedisCache,
    job_id: str,
    paths: list[str],
    force: bool,
    queue: str = "ragops:ingest:queue",
) -> None:
    await cache.lpush_json(
        queue,
        {"job_id": job_id, "paths": paths, "force": force, "enqueued_at": time.time()},
    )


async def get_job(cache: RedisCache, job_id: str) -> JobStatus | None:
    raw = await cache.hgetall(job_key(job_id))
    if not raw:
        return None
    filtered = {k: v for k, v in raw.items() if k in JobStatus.model_fields}
    try:
        return JobStatus(**filtered)
    except Exception:  # noqa: BLE001
        return None


async def process_job(pipeline: IngestionPipeline, cache: RedisCache, job: dict) -> None:
    job_id = job["job_id"]
    paths = list(job.get("paths") or [])
    force = bool(job.get("force"))
    state = await cache.hgetall(job_key(job_id))
    if not state:
        logger.warning("job_missing", job_id=job_id)
        return

    INGESTION_INFLIGHT.inc()
    state.update(status="running", total=len(paths), updated_at=time.time())
    await cache.hset_json(job_key(job_id), state, JOB_TTL_S)
    logger.info("job_started", job_id=job_id, total=len(paths), force=force)

    try:
        for path in paths:
            result = await pipeline.ingest_file(path, force=force)
            state = await cache.hgetall(job_key(job_id))
            documents = list(state.get("documents") or [])
            documents.append(result.model_dump())
            state["documents"] = documents[-500:]
            state["processed"] = int(state.get("processed", 0)) + 1
            if result.status == "indexed":
                state["succeeded"] = int(state.get("succeeded", 0)) + 1
            elif result.status == "skipped":
                state["skipped"] = int(state.get("skipped", 0)) + 1
            else:
                state["failed"] = int(state.get("failed", 0)) + 1
                errors = list(state.get("errors") or [])
                errors.append(f"{path}: {result.error}")
                state["errors"] = errors[-100:]
            state["updated_at"] = time.time()
            await cache.hset_json(job_key(job_id), state, JOB_TTL_S)

        state = await cache.hgetall(job_key(job_id))
        failed = int(state.get("failed", 0))
        state["status"] = "completed_with_errors" if failed else "completed"
        state["updated_at"] = time.time()
        await cache.hset_json(job_key(job_id), state, JOB_TTL_S)
        INGESTION_JOBS.labels(state["status"]).inc()
        logger.info(
            "job_completed",
            job_id=job_id,
            status=state["status"],
            succeeded=state.get("succeeded", 0),
            failed=failed,
            skipped=state.get("skipped", 0),
        )
    except Exception as exc:  # noqa: BLE001 - never crash the worker
        state = await cache.hgetall(job_key(job_id))
        state["status"] = "failed"
        state["updated_at"] = time.time()
        errors = list(state.get("errors") or [])
        errors.append(f"job failure: {type(exc).__name__}: {exc}")
        state["errors"] = errors
        await cache.hset_json(job_key(job_id), state, JOB_TTL_S)
        INGESTION_JOBS.labels("failed").inc()
        logger.error("job_failed", job_id=job_id, error=type(exc).__name__, detail=str(exc))
    finally:
        INGESTION_INFLIGHT.dec()
