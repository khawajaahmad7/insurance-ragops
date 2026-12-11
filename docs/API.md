# REST API reference

Base URL (local Compose): `http://localhost:8080` — Traefik routes `/query`,
`/health`, etc. to gateway replicas and `/ingest`, `/reindex`, `/jobs`,
`/documents`, `/queue` to ingestion replicas.

All JSON responses include the header `X-Request-ID` and
`X-Process-Time-Ms`. Send your own `X-Request-ID` to correlate logs across
services.

Interactive OpenAPI: `http://localhost:8080/docs`.

---

## Gateway

### `POST /query`

Ask a question against the indexed policies.

**Request**

```json
{
  "question": "Does motor insurance cover damage caused by flooding?",
  "top_k": 5,
  "filters": {"source": "data/sample/motor_insurance_policy.md"},
  "rerank": false,
  "use_cache": true
}
```

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `question` | string | yes | 1–4000 chars |
| `top_k` | int | no | 1–50, defaults to `DEFAULT_TOP_K` |
| `filters` | object | no | exact-match payload filter (`source`, `doc_id`, `title`, …) |
| `rerank` | bool | no | overrides `RERANK_ENABLED` |
| `use_cache` | bool | no | default `true` |

**Response `200`**

```json
{
  "request_id": "b8c0e6f2a1d34f5e9c7b2a0d1e3f4a5b",
  "question": "Does motor insurance cover damage caused by flooding?",
  "answer": "Flood and inundation are covered as natural calamities under the comprehensive policy. However, consequential loss and avoidable damage while driving through flooded water are not covered [1].",
  "citations": [
    {
      "index": 1,
      "doc_id": "532a41b9-6ff7-5636-8af5-6dc5aabb3e2b",
      "title": "Motor Insurance Policy Wording",
      "page": 1,
      "section": "Section 5: Flood and Water Damage",
      "source": "data/sample/motor_insurance_policy.md",
      "score": 0.712
    }
  ],
  "contexts": [
    {"id": "...", "text": "...", "score": 0.712, "doc_id": "...", "title": "...",
     "page": 1, "section": "Section 5: Flood and Water Damage",
     "source": "data/sample/motor_insurance_policy.md", "metadata": {}}
  ],
  "abstained": false,
  "abstain_reason": null,
  "retrieved": 5,
  "usage": {"prompt_tokens": 812, "completion_tokens": 64, "total_tokens": 876, "cost_usd": 0.000046},
  "provider": "groq",
  "model": "llama-3.1-8b-instant",
  "cached": false,
  "timings": {"retrieval_ms": 31.2, "embed_ms": 8.1, "search_ms": 4.4,
              "rerank_ms": 0.0, "generation_ms": 612.5, "llm_ms": 608.0,
              "total_ms": 650.1}
}
```

`abstain_reason` is one of `no_relevant_context`, `low_relevance`,
`no_context`, `llm_declined`, or `service_error` (batch endpoint only).

**Errors**

| Status | Cause |
|--------|-------|
| `422` | validation error (empty question, bad top_k) |
| `503` | retrieval or generation unavailable after bounded retries |

### `POST /query/batch`

Evaluate up to 50 questions in one call (max 8 in flight). Returns a list of
`QueryResponse` objects in request order; failed items have
`abstain_reason="service_error"`.

```json
[
  {"question": "What are the major exclusions under the home insurance policy?"},
  {"question": "What is the price of Bitcoin today?"}
]
```

### `GET /health`

Liveness. Always `200` while the process is running.

### `GET /ready`

Readiness. Returns `503` unless retrieval and generation are reachable.

```json
{"status": "ready", "retrieval": true, "generation": true}
```

### `GET /config`

Non-secret runtime configuration (top_k, thresholds, provider/model).

### `GET /stats`

Retrieval vector count / ingestion queue length, proxied from the internal
services.

### `GET /metrics`

Prometheus exposition format (also scraped internally).

---

## Ingestion

### `POST /ingest` (multipart)

Upload one or more documents.

```bash
curl -X POST http://localhost:8080/ingest \
  -F "files=@data/sample/motor_insurance_policy.md" \
  -F "force=false"
```

Response:

```json
{"job_id": "4f1c...", "status": "queued", "files": 1}
```

Allowed extensions: `INGEST_PARSE_EXTENSIONS` (default `.pdf,.txt,.md,.markdown`).
Maximum size: `MAX_UPLOAD_MB` (default 100 MB).

### `POST /ingest/folder`

Index every supported file under a server-side path. The path must be inside
`INGEST_ALLOWED_ROOTS` (default `/data`).

```json
{"path": "/data/sample", "force": false, "recursive": true}
```

### `POST /reindex`

Same body as `/ingest/folder`, but forces re-indexing (`force=true`), deleting
previous vectors for each document before inserting the new version.

### `GET /jobs/{job_id}`

```json
{
  "job_id": "4f1c...",
  "status": "completed",
  "total": 3,
  "processed": 3,
  "succeeded": 3,
  "failed": 0,
  "skipped": 0,
  "documents": [
    {"path": "/data/sample/motor_insurance_policy.md",
     "doc_id": "532a41b9-...", "status": "indexed", "chunks": 7,
     "reason": "new", "error": ""}
  ],
  "errors": [],
  "created_at": 1733790000.0,
  "updated_at": 1733790002.4
}
```

`status`: `queued` → `running` → `completed` |
`completed_with_errors` | `failed`.

### `GET /jobs`

Recent jobs (newest first). Query parameter `limit` (1–200, default 20).

### `GET /documents`

Documents recorded in Redis with their current version and chunk count.

### `GET /queue`

Current ingestion queue length.

---

## Embedding service (internal, `:8001`)

### `POST /embed`

```json
{"texts": ["Does home insurance cover theft?"], "is_query": true}
```

```json
{
  "vectors": [[0.0123, -0.0456, "..."]],
  "dim": 384,
  "model": "BAAI/bge-small-en-v1.5",
  "cached": [false]
}
```

At most 256 texts, 100k characters each. `is_query=true` applies the configured
query prefix. Redis caching is content-addressed.

### `GET /info`, `GET /health`, `GET /ready`, `GET /metrics`

`/ready` returns `503` until the model is loaded. `/info` exposes the backend
(`sentence_transformers` or `hash`).

---

## Retrieval service (internal, `:8002`)

### `POST /retrieve`

```json
{"query": "What is the baggage limit?", "top_k": 5, "filters": null, "rerank": false}
```

```json
{
  "query": "What is the baggage limit?",
  "chunks": [ { "id": "...", "text": "...", "score": 0.66, "...": "..." } ],
  "candidates": 5,
  "model": "BAAI/bge-small-en-v1.5",
  "timings": {"embed_ms": 7.9, "search_ms": 4.1, "rerank_ms": 0.0, "total_ms": 12.3},
  "cached": false
}
```

### `GET /config`, `GET /stats`, `GET /health`, `GET /ready`, `GET /metrics`

`/stats` reports the Qdrant vector count and ingestion queue length.

---

## Generation service (internal, `:8003`)

### `POST /generate`

Takes already-retrieved contexts (the gateway/orchestrator owns retrieval).

```json
{
  "query": "What documents are required for a motor claim?",
  "contexts": [ { "id": "...", "text": "...", "score": 0.71, "title": "...",
                  "page": 3, "section": "...", "source": "...", "metadata": {} } ],
  "model": null,
  "use_cache": true
}
```

Response is the same answer/citations/usage/timings shape as `/query` minus the
gateway orchestration fields. If the LLM returns `INSUFFICIENT_CONTEXT`, the
response has `abstained=true`, `abstain_reason="llm_declined"`.

`503` is returned when the provider is unavailable after `LLM_MAX_RETRIES`.

### `GET /config`, `GET /health`, `GET /ready`, `GET /metrics`

`/ready` is `503` when the provider is not configured (e.g. a real provider
selected without `LLM_API_KEY`).

---

## Error model

All services return FastAPI-style errors:

```json
{"detail": "retrieval service unavailable"}
```

| Status | Meaning |
|--------|---------|
| `400` | bad request (e.g. no supported documents) |
| `403` | path outside allowed ingestion roots |
| `404` | job not found / path not found |
| `413` | payload too large |
| `415` | unsupported file type |
| `422` | schema validation error |
| `429` | rate limited (propagated/retried internally) |
| `502/503` | downstream failure after bounded retries |

## Health check semantics

| Endpoint | Purpose | Used by |
|----------|---------|---------|
| `/health` | liveness only | Docker healthcheck |
| `/ready` | dependency readiness | Traefik / operators |
| `/metrics` | Prometheus scrape | Prometheus |
