# Architecture and design

## 1. Goals and constraints

The system must:

- answer questions about insurance policy coverage, exclusions, eligibility and
  claim procedures with citations;
- abstain when the indexed documents do not support an answer;
- expose **offline** (ingestion) and **online** (query) pipelines as
  independently deployable and independently scalable services;
- survive partial failures (replica loss, LLM outage, invalid documents) without
  corrupting the index or hanging requests;
- be observable (metrics, structured logs, alerts) and reproducible
  (deterministic IDs, versioned prompts/config);
- run with `docker compose up --build -d`.

## 2. Component responsibilities

| Component | Responsibility | State | Scaling |
|-----------|----------------|-------|---------|
| `ingestion-api` | Uploads, folder scans, job creation, job status; validates paths/extensions/size | Stateless | Horizontal |
| Redis queue | Durable-enough FIFO between API and workers (`BLPOP`), job state hashes | Stateful | Managed/single |
| `ingestion-worker` | Parse → clean → chunk → embed → version/dedup → upsert | Stateless | Horizontal (many workers) |
| `embedding` | Open-source sentence-transformers model, batched encoding, query instruction, Redis embedding cache | Model in memory | Horizontal; shared read-only model volume |
| `retrieval` | Query embedding call, Qdrant search, score filtering, optional cross-encoder rerank, short retrieval cache | Stateless | Horizontal |
| `generation` | Prompt assembly, LLM call with timeout/retries, citation parsing, abstention, answer cache | Stateless | Horizontal |
| `gateway` | Public API, answer cache, abstention gate, orchestration, request IDs, batch endpoint | Stateless | Horizontal behind Traefik |
| `chat-ui` | Static browser chat interface; calls the same-origin `/query` API and renders citations/contexts | Stateless | Nginx replica behind Traefik |
| Traefik | L7 ingress + automatic load balancing over Compose replicas | Stateless | Edge |
| Qdrant | Vector + payload storage, filtering, metrics | Stateful | Sharding/replication |
| Prometheus/Grafana/Loki/Promtail/Alertmanager/docker-exporter | Observability | Stateful (TSDB/log store) | Independent |

### Why separate embedding, retrieval and generation?

- The embedding model is CPU/RAM heavy; retrieval and generation are light and
  network-bound. Separate services let each scale on its own bottleneck.
- A reranker can be enabled on retrieval without changing generation.
- The gateway can abstain **before** paying for an LLM call.
- Bulkhead-style isolation means an LLM outage does not stop ingestion or
  retrieval, and an embedding outage degrades gracefully.

## 3. Data model (Qdrant)

Collection: `QDRANT_COLLECTION` (default `insurance_policies`)

- Vector: `EMBEDDING_DIM` (384 for `BAAI/bge-small-en-v1.5`), cosine distance.
- Point ID: deterministic UUIDv5 of `doc_id : chunk_index : sha256(text)`.
- Payload:

| Field | Example | Use |
|-------|---------|-----|
| `text` | "Flood and inundation are covered..." | Prompt context |
| `doc_id` | UUIDv5 of the normalised source path | Versioning / deletion |
| `title` | "Motor Insurance Policy Wording" | Citation |
| `page` | `5` | Citation |
| `section` | "Section 5: Flood and Water Damage" | Citation |
| `source` | `data/sample/motor_insurance_policy.md` | Citation / traceability |
| `chunk_index` | `12` | Ordering / debugging |
| `sha256` | file digest | Cross-document de-duplication |
| `doc_version` | first 12 hex chars of sha256 | Incremental update audit |
| `ingested_at` | epoch seconds | Freshness |
| `content_type` | `pdf` / `text` | Diagnostics |

Keyword payload indexes on `doc_id`, `source`, `sha256`, `title` support exact
filters and fast de-duplication lookups.

When `QDRANT_CLUSTER_ENABLED=true`, the collection is created with
`shard_number` and `replication_factor`; on a single node these must remain
`1` (Qdrant rejects replication > 1).

## 4. Offline pipeline

```mermaid
sequenceDiagram
    participant C as Client
    participant I as Ingestion API
    participant R as Redis
    participant W as Worker
    participant E as Embedding
    participant Q as Qdrant

    C->>I: POST /ingest (files) or /ingest/folder
    I->>I: validate extension, size, allowed path
    I->>R: HSET job:{id} (queued), LPUSH queue
    I-->>C: 202-style {job_id, status}
    W->>R: BRPOP queue
    W->>R: HSET job running
    loop each document
        W->>W: parse (pypdf/text), clean, token-chunk
        W->>W: sha256 dedup check (Redis + Qdrant)
        W->>E: POST /embed (batch, is_query=false)
        E-->>W: normalized vectors
        W->>Q: DELETE old doc_id (if version exists)
        W->>Q: UPSERT points + metadata
        W->>R: update job progress (indexed/skipped/failed)
    end
    W->>R: HSET job completed / completed_with_errors
```

### De-duplication and incremental indexing

1. `doc_id = uuid5(normalised source path)` — stable across re-uploads.
2. `sha256(file)` — content identity.
3. If the digest is already in Redis or found by a Qdrant payload scroll, the
   document is **skipped** (`duplicate_sha256` / `duplicate_indexed_elsewhere`).
4. If the same `doc_id` exists with a different digest, old points are deleted
   and the new version is inserted (reported as `updated`).
5. Point IDs are deterministic, so retries/duplicate upserts are idempotent.

### Error handling

- Unsupported / empty / encrypted PDFs fail that document; the job continues.
- Embedding-service outages are retried with bounded backoff; the document is
  marked failed with a clear error, not partially indexed.
- The worker wraps every job in `try/except`; a bad job never kills the worker.
- Job state and per-document results are persisted in Redis for 7 days.

## 5. Online pipeline

```mermaid
sequenceDiagram
    participant U as User
    participant T as Traefik
    participant G as Gateway
    participant R as Retrieval
    participant E as Embedding
    participant Q as Qdrant
    participant L as LLM API

    U->>T: POST /query
    T->>G: round-robin replica
    G->>G: validate, check answer cache
    G->>R: POST /retrieve {query, top_k, filters, rerank}
    R->>E: POST /embed {texts:[query], is_query:true}
    E-->>R: query vector
    R->>Q: query_points (cosine, payload)
    Q-->>R: chunks + metadata
    R->>R: optional cross-encoder rerank
    R-->>G: chunks + stage timings
    alt top score < ABSTAIN_MIN_SCORE or too few chunks
        G-->>U: abstain (no LLM cost)
    else
        G->>G: check answer cache
        G->>L: chat completion (timeout, bounded retries)
        L-->>G: answer + token usage
        G->>G: parse [n] citations, detect INSUFFICIENT_CONTEXT
        G-->>U: answer + citations + timings + usage
    end
```

### Abstention

Two independent gates:

1. **Retrieval gate** in the gateway: fewer than `ABSTAIN_MIN_CHUNKS` or top
   cosine `< ABSTAIN_MIN_SCORE` → abstain without calling the LLM.
2. **Generation gate**: if the LLM emits `INSUFFICIENT_CONTEXT` (or a recognised
   refusal), the answer is replaced with a standard “insufficient information”
   response and `abstained=true`.

This is measured separately for answerable vs. unanswerable/irrelevant
questions in the evaluation pipeline.

### Caching

| Cache | Key | TTL | Invalidation |
|-------|-----|-----|--------------|
| Embedding | `sha256(text)` + model + is_query | 24 h | content-addressed, always valid |
| Retrieval | normalised query + top_k + filters + collection | 60 s | short TTL tolerates re-indexing |
| Answer (generation) | prompt version + provider/model + query + context hashes | 1 h | content-addressed |
| Answer (gateway) | query + top_k + filters + rerank + model | 1 h | short enough for demo; set `ANSWER_CACHE_TTL_S=0` to disable |

All caches fail open: if Redis is unavailable the pipeline continues without
caching (warnings are logged).

## 6. Scaling and load balancing

| Layer | Mechanism |
|-------|-----------|
| Edge | Traefik Docker provider discovers every gateway replica and balances L7 |
| Gateway → retrieval/generation/embedding | Custom `httpx` client resolves all Docker DNS A records, round-robins, and ejects failed endpoints for 5 s (`services/common/http.py`) |
| Ingestion | Redis list + N `ingestion-worker` replicas; jobs are independent |
| Qdrant | Collection sharding + replication in cluster mode |
| Monitoring | Prometheus `dns_sd_configs` discovers all replicas of every service |

Stateless services use `expose` (not host `ports`), so any replica count works
without port conflicts. Only the edge (Traefik), Qdrant and the observability
UIs publish host ports.

### Qdrant cluster

`qdrant/cluster/docker-compose.cluster.yml` starts a 3-node cluster.
Set `QDRANT_URL` to a reachable node, `QDRANT_CLUSTER_ENABLED=true`,
`QDRANT_SHARD_NUMBER=3`, `QDRANT_REPLICATION_FACTOR=2`; the app creates the
collection with those settings. Retrieval continues while a replica is down if
replication and consistency permit.

## 7. Reliability model

| Failure | Behaviour |
|---------|-----------|
| Embedding replica dies | DNS round-robin + endpoint ejection routes to survivors; ingestion retries |
| Retrieval replica dies | Traefik/gateway move traffic to survivors; failed endpoint cooled down |
| Generation replica dies | Same; LLM failures return a graceful `503` after bounded retries |
| Qdrant node dies | Cluster replication serves reads if quorum/consistency permit; single-node returns `503` |
| LLM API 429/5xx | Bounded exponential backoff, `Retry-After` honoured, then `503` |
| Invalid upload | Rejected with 4xx; ingestion worker stays alive |
| Duplicate upload | SHA-256 dedup skips indexing |
| Irrelevant / unsupported question | Retrieval/LLM abstention, no hallucinated answer |
| Redis down | Caches fail open; ingestion queue unavailable (API reports not ready) |
| High concurrency | Horizontal replicas + Traefik/round-robin; LLM rate limits are the main external cap |

Timeouts: embedding 30–120 s, retrieval 30 s, LLM 30 s (`LLM_TIMEOUT_S`), gateway
90 s. Retries: `HTTP_MAX_RETRIES` (internal) and `LLM_MAX_RETRIES` (LLM).

## 8. Observability

- Every HTTP request gets an `X-Request-ID` (propagated from the caller) and is
  logged with method, path, status and duration.
- Prometheus histograms are deliberately bucketed for RAG latencies (5 ms → 34 s)
  so P50/P95/P99 are meaningful.
- Stage metrics (`ragops_stage_duration_seconds{stage=...}`) separate embedding,
  Qdrant search, rerank and LLM time, making bottlenecks explicit.
- Metrics names are stable and documented in `services/common/metrics.py`.
- Alerts cover availability, error rate, latency, LLM failures, abstention
  anomaly, ingestion failures and empty collection.

## 9. Key design decisions and trade-offs

| Decision | Benefit | Cost |
|----------|---------|------|
| Token-aware chunking (tiktoken, regex fallback) | predictable prompt size, clean overlap | encoding dependency; fallback is approximate |
| 512-token default chunk, 64 overlap | balances context and precision | fewer citations per fact; must tune (see experiments) |
| Single open-source embedding model | consistent indexing/query, no per-token cost | CPU/RAM; model download at first start |
| Deterministic UUIDv5 IDs | idempotent retries, versioning, safe dedup | requires stable source paths |
| Separate embedding service | independent scaling | extra network hop per query |
| Gateway abstention before generation | saves LLM cost, deterministic | threshold needs tuning per embedding model |
| Redis caches everywhere | lower latency/cost | stale answers for up to TTL; disabled for measurement |
| Mock provider by default | zero-cost infrastructure demo | not a quality baseline (reported separately) |

## 10. Security

- Secrets only via environment variables/`.env` (git-ignored); containers never
  contain keys and logs never print them.
- Upload extension/size validation; folder ingestion restricted by
  `INGEST_ALLOWED_ROOTS`.
- Qdrant/Redis are internal-only; Grafana admin password must be changed before
  public exposure; terminate TLS at the edge.
