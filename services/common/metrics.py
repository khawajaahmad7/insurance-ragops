"""Prometheus metrics shared by the services.

Each container runs its own registry; Prometheus scrapes every replica via
DNS service discovery, so scaled services are picked up automatically.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, make_asgi_app

# HTTP level ---------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "ragops_http_requests_total",
    "HTTP requests processed",
    ["service", "method", "path", "status"],
)
HTTP_LATENCY = Histogram(
    "ragops_http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34),
)
STAGE_LATENCY = Histogram(
    "ragops_stage_duration_seconds",
    "Latency of an internal pipeline stage",
    ["service", "stage"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34),
)
STAGE_ERRORS = Counter(
    "ragops_stage_errors_total",
    "Errors raised by an internal pipeline stage",
    ["service", "stage", "error_type"],
)

# Retrieval ----------------------------------------------------------------
RETRIEVAL_CHUNKS = Histogram(
    "ragops_retrieval_chunks_returned",
    "Number of chunks returned by retrieval",
    buckets=(0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50),
)
RETRIEVAL_TOP_SCORE = Histogram(
    "ragops_retrieval_top_score",
    "Similarity score of the best retrieved chunk",
    buckets=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0),
)
ABSTENTIONS = Counter(
    "ragops_abstentions_total",
    "Responses where the system refused to answer",
    ["service", "reason"],
)

# LLM ----------------------------------------------------------------------
LLM_TOKENS = Counter(
    "ragops_llm_tokens_total",
    "Tokens consumed by the LLM",
    ["provider", "model", "kind"],
)
LLM_COST = Counter(
    "ragops_llm_cost_usd_total",
    "Estimated LLM cost in USD",
    ["provider", "model"],
)
LLM_REQUESTS = Counter(
    "ragops_llm_requests_total",
    "Calls made to the LLM provider",
    ["provider", "model", "status"],
)
LLM_LATENCY = Histogram(
    "ragops_llm_call_duration_seconds",
    "Latency of a single LLM provider call",
    ["provider", "model"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34, 60),
)

# Ingestion ----------------------------------------------------------------
INGESTION_DOCS = Counter(
    "ragops_ingestion_documents_total",
    "Documents processed by the offline pipeline",
    ["status"],
)
INGESTION_CHUNKS = Counter(
    "ragops_ingestion_chunks_total",
    "Chunks embedded and indexed",
)
INGESTION_JOBS = Counter(
    "ragops_ingestion_jobs_total",
    "Ingestion jobs by final status",
    ["status"],
)
INGESTION_INFLIGHT = Gauge(
    "ragops_ingestion_inflight_jobs",
    "Ingestion jobs currently being processed",
)
INGESTION_DURATION = Histogram(
    "ragops_ingestion_document_duration_seconds",
    "End-to-end processing time per document",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 60, 120),
)

# Infrastructure -----------------------------------------------------------
QDRANT_VECTORS = Gauge(
    "ragops_qdrant_vectors",
    "Number of vectors stored in a Qdrant collection",
    ["collection"],
)
QDRANT_QUERY_LATENCY = Histogram(
    "ragops_qdrant_query_duration_seconds",
    "Qdrant query latency measured by the application",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)
CACHE_EVENTS = Counter(
    "ragops_cache_events_total",
    "Cache hits and misses",
    ["service", "cache", "result"],
)
DEPENDENCY_REQUESTS = Counter(
    "ragops_dependency_requests_total",
    "Calls to internal dependencies",
    ["source", "target", "status"],
)
DEPENDENCY_LATENCY = Histogram(
    "ragops_dependency_duration_seconds",
    "Latency of calls to internal dependencies",
    ["source", "target"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)


def metrics_app():
    """ASGI app exposing /metrics for a FastAPI service."""
    return make_asgi_app()
