"""Embedding service.

Wraps an open-source sentence-transformers model behind a small REST API so it
can be scaled independently from retrieval/generation.  Query and document
embeddings share the exact same model and preprocessing.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import re
import time
from contextlib import asynccontextmanager

from common.cache import get_cache
from common.config import get_settings
from common.http import close_client
from common.logging import configure_logging, get_logger
from common.metrics import CACHE_EVENTS, STAGE_ERRORS, STAGE_LATENCY, metrics_app
from common.middleware import ObservabilityMiddleware
from common.schemas import EmbedRequest, EmbedResponse
from fastapi import FastAPI, HTTPException
from prometheus_client import Gauge

settings = get_settings()
SERVICE = "embedding"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)

MODEL_LOADED = Gauge("ragops_embedding_model_loaded", "1 when the embedding model is ready")

_WORD_RE = re.compile(r"\w+", re.UNICODE)


class HashEmbedder:
    """Deterministic offline fallback (used for CI / infrastructure tests)."""

    def __init__(self, dim: int):
        self.dim = dim

    def encode(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for token in _WORD_RE.findall(text.lower()):
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                value = int.from_bytes(digest, "big")
                index = value % self.dim
                sign = 1.0 if (value >> 8) & 1 else -1.0
                vec[index] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([round(v / norm, 6) for v in vec])
        return vectors


class Embedder:
    def __init__(self) -> None:
        self.model = None
        self.backend = "unloaded"
        self.dim = settings.embedding_dim
        self.prefix = settings.embedding_query_prefix

    def load(self) -> None:
        backend = os.getenv("EMBEDDING_BACKEND", "sentence_transformers").lower()
        allow_fallback = os.getenv("EMBEDDING_ALLOW_FALLBACK", "false").lower() == "true"
        if backend == "hash":
            self.model = HashEmbedder(settings.embedding_dim)
            self.backend = "hash"
            logger.warning("embedding_backend_hash", dim=settings.embedding_dim)
            return
        try:
            from sentence_transformers import SentenceTransformer

            device = os.getenv("EMBEDDING_DEVICE", "cpu")
            cache_dir = os.getenv("HF_HOME", None)
            self.model = SentenceTransformer(settings.embedding_model, device=device, cache_folder=cache_dir)
            self.dim = int(self.model.get_sentence_embedding_dimension())
            self.backend = "sentence_transformers"
            logger.info(
                "embedding_model_loaded",
                model=settings.embedding_model,
                dim=self.dim,
                device=device,
            )
        except Exception as exc:
            if not allow_fallback:
                logger.error("embedding_model_load_failed", error=type(exc).__name__, detail=str(exc))
                raise
            logger.error("embedding_model_load_failed_fallback", error=type(exc).__name__)
            self.model = HashEmbedder(settings.embedding_dim)
            self.backend = "hash-fallback"

    def encode(self, texts: list[str], is_query: bool) -> list[list[float]]:
        if self.model is None:
            raise RuntimeError("embedding model not loaded")
        prepared = [f"{self.prefix}{t}" if is_query and self.prefix else t for t in texts]
        if isinstance(self.model, HashEmbedder):
            return self.model.encode(prepared, is_query=is_query)
        result = self.model.encode(
            prepared,
            batch_size=settings.embedding_batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [vector.tolist() for vector in result]

    @property
    def ready(self) -> bool:
        return self.model is not None


embedder = Embedder()


def _cache_key(text: str, is_query: bool) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"ragops:emb:{settings.embedding_model}:{int(is_query)}:{digest}"


async def _encode_with_cache(texts: list[str], is_query: bool) -> tuple[list[list[float]], list[bool]]:
    cache = get_cache() if settings.redis_embedding_cache else None
    vectors: list[list[float] | None] = [None] * len(texts)
    cached_flags = [False] * len(texts)

    if cache:
        for i, text in enumerate(texts):
            hit = await cache.get_json(_cache_key(text, is_query))
            if hit is not None and len(hit) == embedder.dim:
                vectors[i] = hit
                cached_flags[i] = True
                CACHE_EVENTS.labels(SERVICE, "embedding", "hit").inc()
            else:
                CACHE_EVENTS.labels(SERVICE, "embedding", "miss").inc()

    missing = [i for i, vec in enumerate(vectors) if vec is None]
    if missing:
        started = time.perf_counter()
        encoded = await asyncio.to_thread(embedder.encode, [texts[i] for i in missing], is_query)
        STAGE_LATENCY.labels(SERVICE, "embed").observe(time.perf_counter() - started)
        for index, vector in zip(missing, encoded):
            vectors[index] = vector
            if cache:
                await cache.set_json(_cache_key(texts[index], is_query), vector, settings.embedding_cache_ttl_s)

    return [v or [] for v in vectors], cached_flags


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(embedder.load)
    MODEL_LOADED.set(1 if embedder.ready else 0)
    if embedder.ready and embedder.dim != settings.embedding_dim:
        logger.error(
            "embedding_dim_mismatch",
            configured=settings.embedding_dim,
            actual=embedder.dim,
            hint="set EMBEDDING_DIM to the model dimension and recreate the collection",
        )
    logger.info("service_started", backend=embedder.backend, dim=embedder.dim)
    yield
    MODEL_LOADED.set(0)
    await get_cache().close()
    await close_client()
    logger.info("service_stopped")


app = FastAPI(title="RAGOps Embedding Service", version="1.0.0", lifespan=lifespan)
app.add_middleware(ObservabilityMiddleware, service_name=SERVICE)
app.mount("/metrics", metrics_app())


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    if not embedder.ready:
        raise HTTPException(status_code=503, detail="embedding model not loaded")
    if embedder.dim != settings.embedding_dim:
        raise HTTPException(
            status_code=503,
            detail=f"embedding dim mismatch: model={embedder.dim} configured={settings.embedding_dim}",
        )
    return {
        "status": "ready",
        "service": SERVICE,
        "backend": embedder.backend,
        "model": settings.embedding_model,
        "dim": embedder.dim,
    }


@app.get("/info")
async def info():
    return {
        "service": SERVICE,
        "model": settings.embedding_model,
        "dim": embedder.dim,
        "backend": embedder.backend,
        "query_prefix": bool(embedder.prefix),
    }


@app.post("/embed", response_model=EmbedResponse)
async def embed(request: EmbedRequest):
    if not request.texts:
        return EmbedResponse(vectors=[], dim=embedder.dim, model=settings.embedding_model)
    if len(request.texts) > 256:
        raise HTTPException(status_code=413, detail="at most 256 texts per request")
    if not embedder.ready:
        raise HTTPException(status_code=503, detail="embedding model not loaded")
    if any(len(t) > 100_000 for t in request.texts):
        raise HTTPException(status_code=413, detail="text too large")
    try:
        vectors, cached = await _encode_with_cache(request.texts, request.is_query)
    except Exception as exc:
        STAGE_ERRORS.labels(SERVICE, "embed", type(exc).__name__).inc()
        logger.error("embedding_failed", error=type(exc).__name__, detail=str(exc))
        raise HTTPException(status_code=500, detail="embedding failed") from exc
    return EmbedResponse(vectors=vectors, dim=embedder.dim, model=settings.embedding_model, cached=cached)
