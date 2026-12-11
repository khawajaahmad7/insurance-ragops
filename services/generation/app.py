"""Generation service: prompt construction, LLM call, citations, abstention."""

from __future__ import annotations

import hashlib
import time
from contextlib import asynccontextmanager

from common.cache import get_cache
from common.config import get_settings
from common.http import close_client
from common.logging import configure_logging, get_logger
from common.metrics import (
    ABSTENTIONS,
    CACHE_EVENTS,
    LLM_COST,
    LLM_TOKENS,
    STAGE_ERRORS,
    STAGE_LATENCY,
    metrics_app,
)
from common.middleware import ObservabilityMiddleware
from common.schemas import Citation, GenerateRequest, GenerateResponse, Usage
from fastapi import FastAPI, HTTPException
from prometheus_client import Gauge

from . import prompt as prompt_lib
from .providers import LLMError, build_provider, close_providers

settings = get_settings()
SERVICE = "generation"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)

READY = Gauge("ragops_generation_ready", "1 when an LLM provider is configured")
PROVIDER_UP = Gauge("ragops_llm_provider_up", "1 when the configured provider is usable")

provider = None
provider_error: str | None = None


def _cache_key(query: str, blocks, model: str) -> str:
    fingerprint = "|".join(f"{b.index}:{hashlib.sha256(b.text.encode()).hexdigest()}" for b in blocks)
    raw = f"{prompt_lib.PROMPT_VERSION}|{provider.name if provider else ''}|{model}|{query}|{fingerprint}"
    return f"ragops:gen:{hashlib.sha256(raw.encode()).hexdigest()}"


def _build_citations(answer: str, blocks) -> list[Citation]:
    indices = prompt_lib.parse_citation_indices(answer, len(blocks))
    if not indices and blocks:
        indices = [1]
    citations: list[Citation] = []
    for index in indices:
        block = blocks[index - 1]
        citations.append(
            Citation(
                index=index,
                title=block.title,
                page=block.page,
                section=block.section,
                source=block.source,
            )
        )
    return citations


@asynccontextmanager
async def lifespan(app: FastAPI):
    global provider, provider_error
    try:
        provider = build_provider(settings)
        provider_error = None
        READY.set(1)
        PROVIDER_UP.set(1)
        logger.info("llm_provider_ready", provider=provider.name, model=settings.llm_model)
    except Exception as exc:  # noqa: BLE001
        provider = None
        provider_error = str(exc)
        READY.set(0)
        PROVIDER_UP.set(0)
        logger.error("llm_provider_init_failed", error=type(exc).__name__, detail=str(exc))
    yield
    READY.set(0)
    PROVIDER_UP.set(0)
    await close_providers()
    await get_cache().close()
    await close_client()
    logger.info("service_stopped")


app = FastAPI(title="RAGOps Generation Service", version="1.0.0", lifespan=lifespan)
app.add_middleware(ObservabilityMiddleware, service_name=SERVICE)
app.mount("/metrics", metrics_app())


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    if provider is None:
        raise HTTPException(status_code=503, detail=f"llm provider unavailable: {provider_error}")
    return {
        "status": "ready",
        "service": SERVICE,
        "provider": provider.name,
        "model": settings.llm_model,
    }


@app.get("/config")
async def config():
    return {
        "provider": provider.name if provider else None,
        "model": settings.llm_model,
        "temperature": settings.llm_temperature,
        "max_tokens": settings.llm_max_tokens,
        "prompt_version": prompt_lib.PROMPT_VERSION,
        "abstain_min_score": settings.abstain_min_score,
        "abstain_min_chunks": settings.abstain_min_chunks,
    }


@app.post("/generate", response_model=GenerateResponse)
async def generate(request: GenerateRequest):
    if provider is None:
        raise HTTPException(status_code=503, detail=f"llm provider unavailable: {provider_error}")

    total_start = time.perf_counter()
    model = request.model or settings.llm_model
    blocks = prompt_lib.build_context_blocks(request.contexts)
    timings: dict[str, float] = {}

    def abstain(reason: str) -> GenerateResponse:
        ABSTENTIONS.labels(SERVICE, reason).inc()
        logger.info("abstained", reason=reason, contexts=len(blocks))
        return GenerateResponse(
            answer="I could not find sufficient information in the indexed policy documents to answer this question.",
            abstained=True,
            abstain_reason=reason,
            provider=provider.name,
            model=model,
            timings={"total_ms": round((time.perf_counter() - total_start) * 1000, 2)},
        )

    if not blocks or len(blocks) < settings.abstain_min_chunks:
        return abstain("no_context")

    top_score = max((float(getattr(c, "score", 0.0) or 0.0) for c in request.contexts), default=0.0)
    if top_score < settings.abstain_min_score:
        return abstain("low_relevance")

    cache = get_cache()
    ckey = _cache_key(request.query, blocks, model)
    if request.use_cache and settings.answer_cache_ttl_s > 0:
        hit = await cache.get_json(ckey)
        if hit:
            CACHE_EVENTS.labels(SERVICE, "answer", "hit").inc()
            response = GenerateResponse(**hit)
            response.cached = True
            return response
        CACHE_EVENTS.labels(SERVICE, "answer", "miss").inc()

    build_start = time.perf_counter()
    system, user = prompt_lib.build_messages(request.query, blocks)
    timings["prompt_ms"] = round((time.perf_counter() - build_start) * 1000, 2)

    llm_start = time.perf_counter()
    try:
        result = await provider.complete(system, user, model, mock_contexts=[b.text for b in blocks])
    except LLMError as exc:
        STAGE_ERRORS.labels(SERVICE, "llm", "LLMError").inc()
        logger.error("llm_call_failed", provider=provider.name, error=str(exc))
        raise HTTPException(status_code=503, detail="LLM provider unavailable after retries") from exc
    except Exception as exc:
        STAGE_ERRORS.labels(SERVICE, "llm", type(exc).__name__).inc()
        logger.error("llm_call_failed", provider=provider.name, error=type(exc).__name__)
        raise HTTPException(status_code=502, detail="LLM generation failed") from exc
    llm_ms = (time.perf_counter() - llm_start) * 1000
    STAGE_LATENCY.labels(SERVICE, "llm").observe(llm_ms / 1000)
    timings["llm_ms"] = round(llm_ms, 2)

    prompt_tokens = result.prompt_tokens or prompt_lib.estimate_tokens(system, user)
    completion_tokens = result.completion_tokens or prompt_lib.estimate_tokens(result.text)
    cost = (
        prompt_tokens / 1_000_000 * settings.llm_input_cost_per_1m
        + completion_tokens / 1_000_000 * settings.llm_output_cost_per_1m
    )
    LLM_TOKENS.labels(result.provider, result.model, "prompt").inc(prompt_tokens)
    LLM_TOKENS.labels(result.provider, result.model, "completion").inc(completion_tokens)
    LLM_COST.labels(result.provider, result.model).inc(cost)

    abstained = prompt_lib.is_abstention(result.text)
    if abstained:
        ABSTENTIONS.labels(SERVICE, "llm_declined").inc()
        response = GenerateResponse(
            answer="I could not find sufficient information in the indexed policy documents to answer this question.",
            citations=[],
            abstained=True,
            abstain_reason="llm_declined",
            usage=Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=round(cost, 8),
            ),
            provider=result.provider,
            model=result.model,
            timings={**timings, "total_ms": round((time.perf_counter() - total_start) * 1000, 2)},
        )
        return response

    citations = _build_citations(result.text, blocks)
    response = GenerateResponse(
        answer=prompt_lib.clean_answer(result.text),
        citations=citations,
        abstained=False,
        usage=Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=round(cost, 8),
        ),
        provider=result.provider,
        model=result.model,
        timings={**timings, "total_ms": round((time.perf_counter() - total_start) * 1000, 2)},
    )
    if request.use_cache and settings.answer_cache_ttl_s > 0:
        await cache.set_json(ckey, response.model_dump(), settings.answer_cache_ttl_s)
    logger.info(
        "generation_completed",
        provider=result.provider,
        model=result.model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=round(cost, 8),
        citations=len(citations),
        timings=response.timings,
    )
    return response
