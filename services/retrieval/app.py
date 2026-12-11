"""Retrieval service: query embedding -> Qdrant search -> optional reranking."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager

from common import qdrant_store as store
from common.cache import get_cache
from common.config import get_settings
from common.http import DependencyError, close_client, request_json
from common.logging import configure_logging, get_logger
from common.metrics import (
    CACHE_EVENTS,
    QDRANT_QUERY_LATENCY,
    QDRANT_VECTORS,
    RETRIEVAL_CHUNKS,
    RETRIEVAL_TOP_SCORE,
    STAGE_ERRORS,
    STAGE_LATENCY,
    metrics_app,
)
from common.middleware import ObservabilityMiddleware
from common.schemas import Chunk, RetrieveRequest, RetrieveResponse
from fastapi import FastAPI, HTTPException
from prometheus_client import Gauge

settings = get_settings()
SERVICE = "retrieval"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)

READY = Gauge("ragops_retrieval_ready", "1 when Qdrant is reachable")
RERANK_READY = Gauge("ragops_rerank_enabled", "1 when reranking is active")


class Reranker:
    def __init__(self) -> None:
        self.model = None
        self.failed = False

    def load(self) -> None:
        try:
            from sentence_transformers import CrossEncoder

            self.model = CrossEncoder(settings.rerank_model)
            logger.info("reranker_loaded", model=settings.rerank_model)
        except Exception as exc:  # noqa: BLE001
            self.failed = True
            logger.error("reranker_load_failed", error=type(exc).__name__, detail=str(exc))

    def score(self, query: str, texts: list[str]) -> list[float]:
        if self.model is None:
            return []
        predictions = self.model.predict([(query, t) for t in texts])
        return [float(p) for p in predictions]


reranker = Reranker()


def _cache_key(query: str, top_k: int, filters: dict | None, rerank: bool) -> str:
    raw = json.dumps(
        {
            "c": settings.qdrant_collection,
            "q": query.strip().lower(),
            "k": top_k,
            "f": filters or {},
            "r": rerank,
        },
        sort_keys=True,
        default=str,
    )
    return f"ragops:retr:{hashlib.sha256(raw.encode()).hexdigest()}"


async def _ensure_collection_with_retry(attempts: int = 10) -> None:
    for attempt in range(1, attempts + 1):
        try:
            await store.ensure_collection(settings)
            logger.info("qdrant_collection_ready", collection=settings.qdrant_collection)
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("qdrant_not_ready", attempt=attempt, error=type(exc).__name__)
            await asyncio.sleep(min(2 * attempt, 10))
    logger.error("qdrant_collection_unavailable")


async def _refresh_vector_gauge() -> None:
    while True:
        try:
            vectors = await store.count(settings)
            QDRANT_VECTORS.labels(settings.qdrant_collection).set(vectors)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _ensure_collection_with_retry()
    if settings.rerank_enabled:
        await asyncio.to_thread(reranker.load)
    RERANK_READY.set(1 if (settings.rerank_enabled and reranker.model is not None) else 0)
    READY.set(1 if await store.ping(settings) else 0)
    gauge_task = asyncio.create_task(_refresh_vector_gauge())
    logger.info("service_started", collection=settings.qdrant_collection)
    yield
    READY.set(0)
    gauge_task.cancel()
    try:
        await gauge_task
    except asyncio.CancelledError:
        pass
    await get_cache().close()
    await store.close_client()
    await close_client()
    logger.info("service_stopped")


app = FastAPI(title="RAGOps Retrieval Service", version="1.0.0", lifespan=lifespan)
app.add_middleware(ObservabilityMiddleware, service_name=SERVICE)
app.mount("/metrics", metrics_app())


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    if not await store.ping(settings):
        raise HTTPException(status_code=503, detail="qdrant unavailable")
    return {
        "status": "ready",
        "service": SERVICE,
        "collection": settings.qdrant_collection,
        "rerank_enabled": bool(settings.rerank_enabled and reranker.model is not None),
    }


@app.get("/config")
async def config():
    return {
        "collection": settings.qdrant_collection,
        "embedding_model": settings.embedding_model,
        "default_top_k": settings.default_top_k,
        "candidates": settings.retrieve_candidates,
        "score_threshold": settings.score_threshold,
        "rerank_enabled": bool(settings.rerank_enabled and reranker.model is not None),
        "rerank_model": settings.rerank_model if settings.rerank_enabled else None,
    }


@app.get("/stats")
async def stats():
    try:
        vectors = await store.count(settings)
    except Exception:  # noqa: BLE001
        vectors = -1
    QDRANT_VECTORS.labels(settings.qdrant_collection).set(max(vectors, 0))
    queue = await get_cache().llen(settings.ingest_queue)
    return {"collection": settings.qdrant_collection, "vectors": vectors, "ingestion_queue": queue}


@app.post("/retrieve", response_model=RetrieveResponse)
async def retrieve(request: RetrieveRequest):
    query = request.query.strip()
    if not query:
        raise HTTPException(status_code=422, detail="query must not be empty")

    top_k = request.top_k or settings.default_top_k
    top_k = max(1, min(50, top_k))
    use_rerank = request.rerank if request.rerank is not None else settings.rerank_enabled
    use_rerank = bool(use_rerank and reranker.model is not None)

    cache = get_cache()
    ckey = _cache_key(query, top_k, request.filters, use_rerank)
    if settings.retrieval_cache_ttl_s > 0:
        hit = await cache.get_json(ckey)
        if hit:
            CACHE_EVENTS.labels(SERVICE, "retrieval", "hit").inc()
            response = RetrieveResponse(**hit)
            response.cached = True
            return response
        CACHE_EVENTS.labels(SERVICE, "retrieval", "miss").inc()

    timings: dict[str, float] = {}
    total_start = time.perf_counter()

    # 1) embed the query with the same model used for indexing
    embed_start = time.perf_counter()
    try:
        embed_payload = await request_json(
            "embedding",
            "/embed",
            json={"texts": [query], "is_query": True},
            timeout=30.0,
            retries=settings.http_max_retries,
            source=SERVICE,
        )
        vector = embed_payload["vectors"][0]
        model = embed_payload.get("model", settings.embedding_model)
    except DependencyError as exc:
        STAGE_ERRORS.labels(SERVICE, "embed_query", type(exc).__name__).inc()
        logger.error("query_embedding_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="embedding service unavailable") from exc
    timings["embed_ms"] = round((time.perf_counter() - embed_start) * 1000, 2)

    # 2) vector search in Qdrant
    candidates = max(top_k, settings.retrieve_candidates) if use_rerank else top_k
    search_start = time.perf_counter()
    try:
        points = await store.search(
            vector,
            limit=candidates,
            filters=request.filters,
            score_threshold=settings.score_threshold if settings.score_threshold > 0 else None,
            settings=settings,
        )
    except Exception as exc:
        STAGE_ERRORS.labels(SERVICE, "qdrant_search", type(exc).__name__).inc()
        logger.error("qdrant_search_failed", error=type(exc).__name__, detail=str(exc))
        raise HTTPException(status_code=503, detail="vector store unavailable") from exc
    search_ms = (time.perf_counter() - search_start) * 1000
    QDRANT_QUERY_LATENCY.observe(search_ms / 1000)
    STAGE_LATENCY.labels(SERVICE, "qdrant_search").observe(search_ms / 1000)
    timings["search_ms"] = round(search_ms, 2)

    chunks: list[Chunk] = []
    for point in points:
        payload = dict(point.payload or {})
        metadata = {
            "sha256": payload.get("sha256", ""),
            "chunk_index": payload.get("chunk_index"),
            "vector_score": round(float(point.score), 6),
            "ingested_at": payload.get("ingested_at"),
            "doc_version": payload.get("doc_version"),
        }
        chunks.append(
            Chunk(
                id=str(point.id),
                text=payload.get("text", ""),
                score=round(float(point.score), 6),
                doc_id=payload.get("doc_id", ""),
                title=payload.get("title", ""),
                page=payload.get("page"),
                section=payload.get("section", ""),
                source=payload.get("source", ""),
                metadata=metadata,
            )
        )

    if use_rerank and chunks:
        rerank_start = time.perf_counter()
        try:
            scores = await asyncio.to_thread(reranker.score, query, [c.text for c in chunks])
            for chunk, score in zip(chunks, scores):
                chunk.metadata["rerank_score"] = round(score, 6)
            chunks.sort(key=lambda c: c.metadata.get("rerank_score", 0.0), reverse=True)
            chunks = chunks[:top_k]
        except Exception as exc:  # noqa: BLE001 - fall back to vector order
            STAGE_ERRORS.labels(SERVICE, "rerank", type(exc).__name__).inc()
            logger.warning("rerank_failed", error=type(exc).__name__)
            chunks = chunks[:top_k]
        timings["rerank_ms"] = round((time.perf_counter() - rerank_start) * 1000, 2)
    else:
        chunks = chunks[:top_k]
        timings["rerank_ms"] = 0.0

    timings["total_ms"] = round((time.perf_counter() - total_start) * 1000, 2)
    RETRIEVAL_CHUNKS.observe(len(chunks))
    top_score = max((c.score for c in chunks), default=0.0)
    RETRIEVAL_TOP_SCORE.observe(top_score)

    response = RetrieveResponse(
        query=query,
        chunks=chunks,
        candidates=len(points),
        model=model,
        timings=timings,
        cached=False,
    )
    if settings.retrieval_cache_ttl_s > 0 and chunks:
        await cache.set_json(ckey, response.model_dump(), settings.retrieval_cache_ttl_s)
    logger.info(
        "retrieval_completed",
        chunks=len(chunks),
        candidates=len(points),
        top_score=top_score,
        rerank=use_rerank,
        doc_ids=[chunk.doc_id for chunk in chunks][:10],
        timings=timings,
    )
    return response
