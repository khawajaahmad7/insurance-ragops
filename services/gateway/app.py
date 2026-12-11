"""API gateway / orchestrator for the online query pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager

from common.cache import get_cache
from common.config import get_settings
from common.http import DependencyError, close_client, request, request_json
from common.logging import configure_logging, current_request_id, get_logger
from common.metrics import (
    ABSTENTIONS,
    CACHE_EVENTS,
    STAGE_ERRORS,
    STAGE_LATENCY,
    metrics_app,
)
from common.middleware import ObservabilityMiddleware
from common.query import expand_short_query
from common.schemas import Chunk, Citation, QueryRequest, QueryResponse, Usage
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

settings = get_settings()
SERVICE = "gateway"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)

ABSTAIN_ANSWER = (
    "I can only answer questions about the indexed insurance policy documents "
    "(coverage, exclusions, eligibility and claims), and I could not find enough "
    "information in those documents to answer this question."
)


def _cache_key(request_body: QueryRequest, top_k: int, rerank: bool, question: str | None = None) -> str:
    raw = json.dumps(
        {
            "q": (question or request_body.question).strip().lower(),
            "k": top_k,
            "f": request_body.filters or {},
            "r": rerank,
            "m": settings.llm_model,
            "p": settings.llm_provider,
            "v": 2,
        },
        sort_keys=True,
        default=str,
    )
    return f"ragops:answer:{hashlib.sha256(raw.encode()).hexdigest()}"


def _enrich_citations(citations: list[Citation], chunks: list[Chunk]) -> list[Citation]:
    enriched: list[Citation] = []
    for citation in citations:
        if 1 <= citation.index <= len(chunks):
            chunk = chunks[citation.index - 1]
            enriched.append(
                Citation(
                    index=citation.index,
                    doc_id=citation.doc_id or chunk.doc_id,
                    title=citation.title or chunk.title,
                    page=citation.page if citation.page is not None else chunk.page,
                    section=citation.section or chunk.section,
                    source=citation.source or chunk.source,
                    score=chunk.score,
                )
            )
        else:
            enriched.append(citation)
    return enriched


def _abstain(reason: str, request_id: str, question: str, chunks: list[Chunk], timings: dict) -> QueryResponse:
    ABSTENTIONS.labels(SERVICE, reason).inc()
    logger.info("gateway_abstained", reason=reason, retrieved=len(chunks), top_score=_top_score(chunks))
    return QueryResponse(
        request_id=request_id,
        question=question,
        answer=ABSTAIN_ANSWER,
        abstained=True,
        abstain_reason=reason,
        retrieved=len(chunks),
        contexts=chunks,
        timings=timings,
    )


def _top_score(chunks: list[Chunk]) -> float:
    return round(max((c.score for c in chunks), default=0.0), 4)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "service_started",
        retrieval=settings.retrieval_url,
        generation=settings.generation_url,
        provider=settings.llm_provider,
    )
    yield
    await get_cache().close()
    await close_client()
    logger.info("service_stopped")


app = FastAPI(
    title="RAGOps Insurance RAG API",
    version="1.0.0",
    description="Scalable insurance policy RAG gateway. POST /query to ask a question.",
    lifespan=lifespan,
)
app.add_middleware(ObservabilityMiddleware, service_name=SERVICE)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/metrics", metrics_app())


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    checks: dict[str, bool] = {}
    for dependency in ("retrieval", "generation"):
        try:
            response = await request(
                dependency,
                "/ready",
                method="GET",
                timeout=2.0,
                retries=0,
                source=SERVICE,
            )
            checks[dependency] = response.status_code < 500
        except Exception:  # noqa: BLE001
            checks[dependency] = False
    if not all(checks.values()):
        raise HTTPException(status_code=503, detail=checks)
    return {"status": "ready", **checks}


@app.get("/config")
async def config():
    return {
        "service": SERVICE,
        "default_top_k": settings.default_top_k,
        "score_threshold": settings.score_threshold,
        "abstain_min_score": settings.abstain_min_score,
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "rerank_enabled": settings.rerank_enabled,
    }


@app.get("/stats")
async def stats():
    try:
        retrieval = await request_json("retrieval", "/stats", method="GET", timeout=5.0, retries=1, source=SERVICE)
    except DependencyError:
        retrieval = {"error": "unavailable"}
    try:
        ingestion = await request_json("ingestion-api", "/stats", method="GET", timeout=5.0, retries=1, source=SERVICE)
    except DependencyError:
        ingestion = {"error": "unavailable"}
    return {"retrieval": retrieval, "ingestion": ingestion}


@app.post("/query", response_model=QueryResponse)
async def query(request_body: QueryRequest):
    question = request_body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="question must not be empty")
    retrieval_question = expand_short_query(question)
    if retrieval_question != question:
        logger.info("query_expanded", original=question, expanded=retrieval_question)
    rid = current_request_id() or "unknown"
    top_k = request_body.top_k or settings.default_top_k
    rerank = request_body.rerank if request_body.rerank is not None else settings.rerank_enabled
    # A short/expanded intent is a request for a broad summary; widen retrieval.
    effective_top_k = max(top_k, 10) if retrieval_question != question else top_k
    started = time.perf_counter()
    cache = get_cache()
    cache_key = _cache_key(request_body, effective_top_k, rerank, question=retrieval_question)

    if request_body.use_cache and settings.answer_cache_ttl_s > 0:
        hit = await cache.get_json(cache_key)
        if hit:
            CACHE_EVENTS.labels(SERVICE, "answer", "hit").inc()
            response = QueryResponse(**hit)
            response.request_id = rid
            response.question = question
            response.cached = True
            response.timings = {
                **response.timings,
                "total_ms": round((time.perf_counter() - started) * 1000, 2),
            }
            return response
        CACHE_EVENTS.labels(SERVICE, "answer", "miss").inc()

    # 1) retrieval
    retrieve_start = time.perf_counter()
    try:
        retrieval = await request_json(
            "retrieval",
            "/retrieve",
            json={
                "query": retrieval_question,
                "top_k": effective_top_k,
                "filters": request_body.filters,
                "rerank": rerank,
            },
            timeout=settings.gateway_request_timeout_s,
            retries=1,
            source=SERVICE,
        )
    except DependencyError as exc:
        STAGE_ERRORS.labels(SERVICE, "retrieval", type(exc).__name__).inc()
        logger.error("retrieval_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="retrieval service unavailable") from exc
    retrieve_ms = (time.perf_counter() - retrieve_start) * 1000
    STAGE_LATENCY.labels(SERVICE, "retrieve").observe(retrieve_ms / 1000)

    chunks = [Chunk(**item) for item in retrieval.get("chunks", [])]
    top_k_actual = effective_top_k
    timings = {
        "retrieval_ms": round(retrieve_ms, 2),
        "embed_ms": retrieval.get("timings", {}).get("embed_ms", 0.0),
        "search_ms": retrieval.get("timings", {}).get("search_ms", 0.0),
        "rerank_ms": retrieval.get("timings", {}).get("rerank_ms", 0.0),
        "retrieval_cache": float(bool(retrieval.get("cached"))),
    }

    if len(chunks) < settings.abstain_min_chunks:
        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return _abstain("no_relevant_context", rid, question, chunks, timings)
    if _top_score(chunks) < settings.abstain_min_score:
        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return _abstain("low_relevance", rid, question, chunks, timings)

    # 2) generation
    generation_start = time.perf_counter()
    try:
        generated = await request_json(
            "generation",
            "/generate",
            json={
                "query": retrieval_question,
                "contexts": [chunk.model_dump() for chunk in chunks],
                "model": settings.llm_model,
                "use_cache": request_body.use_cache,
            },
            timeout=settings.gateway_request_timeout_s,
            retries=1,
            source=SERVICE,
        )
    except DependencyError as exc:
        STAGE_ERRORS.labels(SERVICE, "generation", type(exc).__name__).inc()
        logger.error("generation_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="generation service unavailable") from exc
    generation_ms = (time.perf_counter() - generation_start) * 1000
    STAGE_LATENCY.labels(SERVICE, "generate").observe(generation_ms / 1000)
    timings["generation_ms"] = round(generation_ms, 2)
    timings["llm_ms"] = generated.get("timings", {}).get("llm_ms", 0.0)
    timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)

    citations = _enrich_citations([Citation(**c) for c in generated.get("citations", [])], chunks)
    response = QueryResponse(
        request_id=rid,
        question=question,
        answer=generated.get("answer", ""),
        citations=citations,
        contexts=chunks,
        abstained=bool(generated.get("abstained")),
        abstain_reason=generated.get("abstain_reason"),
        retrieved=len(chunks),
        usage=Usage(**generated.get("usage", {})),
        provider=generated.get("provider", ""),
        model=generated.get("model", ""),
        cached=bool(generated.get("cached")),
        timings=timings,
    )

    # Cache abstentions too: they are deterministic for a fixed index and make
    # the demo resilient to temporary LLM rate limits. TTL bounds staleness.
    if request_body.use_cache and settings.answer_cache_ttl_s > 0:
        await cache.set_json(cache_key, response.model_dump(), settings.answer_cache_ttl_s)

    logger.info(
        "query_answered",
        abstained=response.abstained,
        retrieved=len(chunks),
        top_score=_top_score(chunks),
        top_k=top_k_actual,
        citations=len(citations),
        doc_ids=[chunk.doc_id for chunk in chunks][:10],
        provider=response.provider,
        timings=timings,
    )
    return response


@app.post("/query/batch", response_model=list[QueryResponse])
async def query_batch(requests: list[QueryRequest]):
    if not requests:
        return []
    if len(requests) > 50:
        raise HTTPException(status_code=413, detail="at most 50 queries per batch")
    semaphore = asyncio.Semaphore(8)

    async def _one(item: QueryRequest) -> QueryResponse:
        async with semaphore:
            return await query(item)

    results = await asyncio.gather(*[_one(item) for item in requests], return_exceptions=True)
    output: list[QueryResponse] = []
    for item, result in zip(requests, results):
        if isinstance(result, Exception):
            output.append(
                QueryResponse(
                    request_id="error",
                    question=item.question,
                    answer=ABSTAIN_ANSWER,
                    abstained=True,
                    abstain_reason="service_error",
                )
            )
        else:
            output.append(result)
    return output
