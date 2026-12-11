# Technical report — RAGOps: a scalable insurance RAG system

## Abstract

RAGOps is a production-oriented Retrieval-Augmented Generation system for
insurance policy question answering. It separates the offline ingestion pipeline
from the online query pipeline, shares a single Qdrant collection and embedding
model, and deploys every stateless stage as an independently scalable container.
The stack includes Redis caching and queueing, Traefik load balancing,
Prometheus/Grafana monitoring, Loki centralized logging, Alertmanager alerts and
a Docker-stats resource exporter. Quality is measured with Ragas plus deterministic
lexical fallbacks and separate abstention scoring; load behaviour is measured
with Locust and a closed-loop replica benchmark. This report documents the
design, the evaluation methodology, offline and live measured results (including
1/2/4-replica scaling, reranking, fault tolerance, observability and a full real
Groq LLM + Ragas evaluation), and the procedure to reproduce them.

> **Environment note.** Docker was available and the complete Compose stack was
> deployed locally. The live evaluation, top-k/rerank experiments, replica
> scaling benchmark, fault-tolerance checks and observability verification were
> executed against the running stack (real `bge-small-en-v1.5` embeddings and
> Qdrant). A Groq API key was provided and used for the real LLM + Ragas run;
> the free daily token quota was exhausted during the batch, so the report
> distinguishes successful-sample Ragas scores, 429-driven over-abstentions, and
> rate-limit-polluted batch latency from clean single-request latency. The
> system is live on AWS EC2 with Caddy TLS and a Vercel frontend. 36
> automated tests pass and `docker compose config` is valid.

## 1. Introduction

The assignment asks for more than a functional chatbot: independent scaling,
containerized deployment, monitoring, centralized logging, performance
benchmarking and automated quality evaluation. The implementation addresses each
requirement directly:

- **Independent scaling:** five separately built service images; only stateless
  services are replicated; stateful Qdrant/Redis are isolated.
- **Deployment:** one `docker compose up --build -d` command after `.env`.
- **Monitoring:** per-service Prometheus metrics with histograms suited to RAG
  latency; provisioned Grafana dashboard; seven alert rules.
- **Logging:** JSON logs on stdout with request IDs and retrieved document IDs,
  shipped by Promtail to Loki.
- **Benchmarking:** Locust scenarios and a replica-scaling benchmark.
- **Quality evaluation:** 50-question dataset, Ragas metrics, abstention
  accuracy, lexical fallbacks, an experiment matrix and fault-tolerance tests.

## 2. System architecture

The architecture is documented in detail in
[ARCHITECTURE.md](ARCHITECTURE.md). In summary:

- **Offline:** ingestion API → Redis queue → N workers → parse/clean/chunk →
  embedding service → Qdrant upsert, with SHA-256 dedup and versioned updates.
- **Online:** browser chat UI (nginx) → Traefik → gateway replicas → retrieval
  replicas (embedding + Qdrant + optional rerank) → gateway abstention gate →
  generation replicas → LLM API, with answer caching and citation parsing. The
  UI renders answer text, citations, retrieved context and latency/token
  metadata from the same-origin REST API.
- **Observability:** Prometheus scrapes every replica via DNS service discovery;
  Grafana joins metrics and Loki logs; Alertmanager handles availability, error,
  latency and quality alerts.

![RAGOps architecture](assets/architecture.png)

*Figure 1 - Offline ingestion and online query pipelines share one Qdrant
collection and one embedding model; the observability stack runs independently.*

Two design choices matter most:

1. **The gateway owns abstention before generation.** If the best cosine score is
   below `ABSTAIN_MIN_SCORE`, no LLM call is made. This reduces cost and makes
   behaviour deterministic under retrieval failure.
2. **Embedding is a separate service.** Indexing and querying share exactly the
   same model and preprocessing (critical for retrieval consistency), while the
   service can be scaled and cached independently.

## 3. Implementation

### 3.1 Ingestion

- PDFs via `pypdf`, text/Markdown read directly; encrypted/empty/unsupported
  files are rejected per document without failing the job.
- Cleaning removes control characters, repeated whitespace, standalone page
  numbers, and normalises line endings.
- Token-aware chunking uses `tiktoken` (`cl100k_base`) when available and a
  deterministic regex tokeniser otherwise. The same code is used at index time,
  so chunk boundaries are reproducible.
- Section headings are tracked across pages (numbered headings, uppercase titles,
  “Section/Article/Exclusion/…” prefixes, title-case lines) and every chunk
  carries a best-effort page and section label for citations.
- De-duplication/versioning: `doc_id = uuid5(normalised source path)`, point ID =
  `uuid5(doc_id, chunk_index, sha256(text))`, content dedup via `sha256(file)` in
  Redis and Qdrant. Re-uploading changed content deletes the previous version.
- Workers are stateless processes consuming a Redis list; job state is stored in
  Redis hashes for 7 days. This gives multiple workers, retries and a queryable
  job API.

### 3.2 Retrieval and generation

- Query embedding calls the embedding service with `is_query=true`; the same
  normalisation is applied to documents.
- Qdrant uses cosine similarity with a configurable score threshold and exact
  payload filters (`source`, `doc_id`, `title`, …).
- Reranking is optional (cross-encoder `BAAI/bge-reranker-base`) and can be
  toggled per request or by environment.
- Prompts contain numbered context blocks with title/page/section, strict
  instructions to use only the context, inline `[n]` citations, and an
  `INSUFFICIENT_CONTEXT` sentinel.
- Providers: Groq, OpenAI, any OpenAI-compatible endpoint, Gemini, and a
  deterministic mock provider. All use bounded retries with exponential backoff,
  `Retry-After` handling and timeouts; 4xx responses are not retried.
- Costs are estimated from token counts and configurable per-million prices; no
  credentials are ever logged.

### 3.3 Gateway and caching

The gateway validates requests, checks the answer cache, calls retrieval,
abstains before generation when appropriate, calls generation, enriches
citations with document metadata and scores, records timings and returns the
structured answer. An internal `httpx` client resolves all Docker DNS A records
for a service, round-robins across replicas and ejects failing endpoints for a
five-second cooldown.

### 3.4 Observability

Metrics include throughput, HTTP latency histograms (P50/P95/P99), per-stage
latency (embed/search/rerank/LLM), errors, tokens, cost, ingestion outcomes,
Qdrant vector count/query latency, cache events and container CPU/memory.
Alerts: `ServiceDown`, `HighErrorRate`, `HighLatencyP95`, `LLMProviderFailures`,
`HighAbstentionRate`, `IngestionFailures`, `QdrantCollectionEmpty`. Logs are JSON
with `timestamp`, `level`, `service`, `request_id`, `event`, timings and
retrieved document IDs; no secrets are logged.

## 4. Dataset

`evaluation/dataset/qa.jsonl` contains 50 questions: 15 simple factual, 10
complex/conditional, 10 cross-document, 5 exclusions/limitations, 5 unanswerable
and 5 irrelevant. Each has a manually verified reference answer, reference
contexts, source documents and an abstention label. The repository ships an
internally consistent sample corpus in `data/sample`; the UBL Insurers wordings
can be downloaded with `scripts/download_dataset.py` for the official run. See
[DATASET.md](DATASET.md).

## 5. Evaluation methodology

### 5.1 Metrics

- **Faithfulness** — fraction of answer claims supported by retrieved context.
- **Answer relevancy** — how directly the answer addresses the question.
- **Context precision** — whether relevant chunks rank above irrelevant ones.
- **Context recall** — whether sufficient reference evidence was retrieved.
- **Answer correctness** — agreement with the reference answer.
- **Latency** — client-measured end-to-end and stage timings.
- **Abstention** — correct abstention on unanswerable/irrelevant questions
  (false-answer rate) and over-abstention on answerable questions.

Ragas is used when a judge LLM is configured; deterministic lexical versions of
every metric are always reported and are used as a fallback. This avoids a
vendor dependency for CI while still supporting the required framework.

### 5.2 Experiment matrix

| Parameter | Values |
|-----------|--------|
| Chunk size | 256, 512, 1024 tokens |
| Overlap | 0%, 10%, 20% |
| Top-k | 3, 5, 10 |
| Reranking | off / on |
| Embedding / LLM | configurable; production bge-small + hosted LLM |

`evaluation/run_experiments.py` runs top-k × rerank against a live stack.
`scripts/run_chunk_experiments.ps1` re-indexes each chunk/overlap configuration
and runs the evaluation. `scripts/offline_experiments.py` runs the same matrix
offline with in-memory Qdrant, hash embeddings and the mock LLM (proxy results).

## 6. Results

### 6.1 Offline deterministic smoke test (actual, measured)

Configuration: in-memory Qdrant, 384-d hash embeddings, mock extractive LLM,
section-aware chunking at 96 tokens / overlap 16, top-k 5, 3 sample documents
→ 24 chunks, 50 questions. Artifact: `evaluation/results/offline_smoke.json`.

| Metric | Value |
|---|---:|
| Faithfulness | 0.9670 |
| Answer relevancy | 0.2470 |
| Context precision | 0.2800 |
| Context recall | 0.7602 |
| Answer correctness | 0.3418 |
| Abstention accuracy | 1.0000 |
| Answerable answered | 1.0000 |
| Unanswerable/irrelevant abstained | 1.0000 |
| Avg / P50 / P95 latency | 42.9 / 46.6 / 77.3 ms |
| Ingestion throughput | 24 chunks in 0.017 s (≈1,400 chunks/s) |

Interpretation: the deterministic mock copies/paraphrases context sentences and
cannot produce a real LLM answer, so answer relevancy and correctness are low;
faithfulness is high because every sentence comes from context. The result
validates ingestion/dedup, retrieval, page/section metadata, citation parsing,
the abstention gates and the measurement code end to end. It is explicitly **not**
a production quality baseline.

### 6.2 Offline proxy experiments (actual, measured)

Artifact: `evaluation/results/offline_experiments.json`. Chunk/overlap with
top-k 5 and no rerank:

| Chunk | Overlap | Chunks | Precision | Recall | Correctness | Abstain | Avg ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 256 | 0% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 48.7 |
| 256 | 10% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 50.1 |
| 256 | 20% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 48.4 |
| 512 | 0% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 45.5 |
| 512 | 10% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 45.2 |
| 512 | 20% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 47.0 |
| 1024 | 0% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 48.1 |
| 1024 | 10% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 45.7 |
| 1024 | 20% | 24 | 0.275 | 0.796 | 0.335 | 1.000 | 46.2 |

**Why the chunk-size rows are identical.** Production chunking is *section
aware*: a chunk never crosses a section boundary (this is what makes citations
accurate). The three sample documents have short sections, so every section is
smaller than 256 tokens and the 256/512/1024 configurations all produce the same
24 chunks. The matrix differentiates on long UBL policy sections; run
`scripts/run_chunk_experiments.ps1` after placing the UBL snapshot in
`data/ubl`.

Top-k and reranking proxy (chunk 512, overlap 10%):

| top_k | Rerank | Precision | Recall | Correctness | Abstain | Avg ms | P95 ms |
|---:|:---:|---:|---:|---:|---:|---:|---:|
| 3 | off | 0.333 | 0.680 | 0.311 | 1.000 | 51.7 | 86.8 |
| 3 | on | 0.442 | 0.786 | 0.353 | 1.000 | 48.7 | 90.8 |
| 5 | off | 0.275 | 0.796 | 0.335 | 1.000 | 42.4 | 78.0 |
| 5 | on | 0.335 | 0.842 | 0.342 | 1.000 | 47.1 | 92.0 |
| 10 | off | 0.215 | 0.892 | 0.334 | 1.000 | 50.6 | 79.0 |
| 10 | on | 0.215 | 0.892 | 0.331 | 1.000 | 52.3 | 89.3 |

The proxy reranker is deterministic query/chunk token overlap, not a
cross-encoder. Even so, the direction matches the live run below: reranking
improves precision/recall at a latency cost, and larger top-k raises recall while
lowering precision/correctness.

![Top-k comparison](assets/topk_comparison.png)

*Figure 2 - Top-k retrieval comparison with the mock generator (infrastructure
and ranking proxy; the real-LLM quality result is in §6.4).*

### 6.3 Live deployment results (real bge-small + Qdrant, mock LLM)

The complete Compose stack was deployed with section-aware chunking at 128
tokens / 16 overlap (29 vectors from the three sample documents). The same 50
questions were sent to `http://localhost:8080` with caches disabled
(`REDIS_EMBEDDING_CACHE=false`, `RETRIEVAL_CACHE_TTL_S=0`,
`ANSWER_CACHE_TTL_S=0`) and mock generation. Answers are extractive, so this
measures the **retrieval/plumbing path**, not LLM quality.

| Metric | Value |
|---|---:|
| Faithfulness | 0.9761 |
| Answer relevancy | 0.2323 |
| Context precision | 0.4450 |
| Context recall | 0.9096 |
| Answer correctness | 0.4026 |
| Abstention accuracy | 0.8600 |
| Answerable answered | 1.0000 |
| Unanswerable/irrelevant abstained | 0.3000 |
| Avg / P50 / P95 / P99 latency | 138.6 / 135.9 / 189.5 / 235.3 ms |

Live top-k matrix (caches disabled, warm connection pools):

| top_k | Precision | Recall | Correctness | Avg ms | P95 ms |
|---:|---:|---:|---:|---:|---:|
| 3 | 0.5750 | 0.8905 | 0.4319 | 151 | 210 |
| 5 | 0.4450 | 0.9096 | 0.4026 | 173 | 238 |
| 10 | 0.3025 | 0.9452 | 0.3346 | 144 | 193 |

Live reranker comparison (`BAAI/bge-reranker-base`, CPU, 30 candidates):

| Config | Precision | Recall | Correctness | Avg ms | P95 ms |
|---|---:|---:|---:|---:|---:|
| top-k 5, no rerank | 0.4450 | 0.9096 | 0.4026 | 140 | 204 |
| top-k 5, cross-encoder rerank | 0.4800 | 0.9259 | 0.3932 | 7665 | 8281 |

Findings:

- Top-k 3 maximised precision and lexical correctness in this corpus; top-k 10
  maximised recall but added irrelevant context and reduced precision. This is
  the classic precision/recall trade-off.
- Reranking improved precision (+3.5 pp) and recall (+1.6 pp) but cost ~7.5 s per
  query on CPU (30 candidates, 50 questions). A GPU or a smaller reranker is
  required for production; the design keeps reranking optional per request.
- The mock generator cannot judge topical relevance, so it answers 7 of the 10
  unanswerable/irrelevant questions. The real LLM in §6.4 abstained on all 10
  (0% false answers), confirming that the LLM abstention prompt is the effective
  second gate.
- Observability was verified live: all Prometheus targets up (10/10 in the final
  single-gateway deployment, 11/11 during the two-gateway fault test, including
  two ingestion-worker replicas), Grafana healthy with Prometheus + Loki
  datasources and the provisioned dashboard, Loki returning structured logs,
  Alertmanager healthy with no firing alerts, and the Docker-stats exporter
  reporting CPU and memory for all 15 running containers with Compose service
  labels. This exporter replaced cAdvisor, which cannot read Docker Desktop's
  overlay layer metadata.

### 6.4 Real Groq LLM + Ragas evaluation (measured)

Hosted generation uses Groq `openai/gpt-oss-120b` with an `allam-2-7b`
fallback, a 6 requests/minute limiter and a 24 h answer cache. The recorded
Ragas quality run used `qwen/qwen3.8-27b` for generation and as the judge: it is
fast, follows the citation instruction, and was the best available model before
its free daily quota was exhausted. The hosted switch to `gpt-oss-120b` uses a
separate quota and produces equivalent answers in the single-request tests.

Configuration: 50 questions, top-k 5, section-aware chunking (128/16), real
`bge-small-en-v1.5` + Qdrant. Artifacts:
`evaluation/results/latest_groq_baseline.*` (Ragas) and
`latest_groq_live_gptoss.*` (hosted-model latency/abstention run).

| Metric | Ragas | Lexical fallback |
|---|---:|---:|
| Faithfulness | 0.9444 | 0.8615 |
| Answer relevancy | 0.9256 | 0.3576 |
| Context precision | 1.0000 | 0.4278 |
| Context recall | 1.0000 | 0.9155 |
| Answer correctness | 0.8556 | 0.6846 |
| Abstention accuracy | 0.9200 | – |
| Answerable answered | 0.9000 | – |
| Unanswerable/irrelevant correctly abstained | 1.0000 | – |
| False-answer rate on unanswerable | 0.0000 | – |

![Ragas metrics](assets/ragas_metrics.png)

*Figure 3 - Ragas scores for the successful-sample 50-question real-LLM run.*

Interpretation:

- **The real LLM abstained on all 10 unanswerable/irrelevant questions**
  (0% false-answer rate), including the Bitcoin and spacecraft probes. This is
  the behaviour the mock generator could not provide.
- 36 of 40 answerable questions were answered. The four gaps were free-tier
  **HTTP 429** responses after retries; the gateway correctly returned a
  graceful `503`, which the evaluator counts as an over-abstention. They are not
  retrieval or prompt failures.
- Ragas scores are computed over the successful samples. Context precision and
  recall are perfect on this small corpus; answer correctness is 0.856.
- **Latency is not representative in the batch run** (12.3 s average, 42.7 s
  P95) because of 429 backoff. Sequential hosted requests measured ~0.4–1.5 s;
  a pre-warmed cached answer returns in ~45 ms locally (plus tunnel overhead). The free Groq model limit
  observed during the run was 200,000 tokens/day, with aggressive per-minute
  limits. The hosted configuration therefore throttles requests, falls back to
  another model, and caches answers; a paid tier or local model is required for
  production throughput.

A separate hosted-model run without the Ragas judge produced lexical
correctness 0.6535, abstention accuracy 0.90, 10/10 correct abstentions and an
average latency of 11.5 s that is likewise dominated by free-tier 429 backoff.

![Chat interface](assets/chat_ui.png)

*Figure 4 - Live browser chat: grounded answer, source citation, retrieved
context, cache status, tokens and latency.*

![Grafana dashboard](assets/grafana_dashboard.png)

*Figure 5 - Provisioned Grafana dashboard: throughput, error rate, P95/P99,
per-stage latency, Qdrant latency, ingestion, CPU/memory, tokens and Loki logs.*

### 6.5 Live load and scalability results

Measured with `load-testing/bench_replicas.py` against the running stack (mock LLM,
caches disabled), 25 concurrent users for **20 s** per replica count. These
isolate infrastructure scaling; real Groq throughput is limited by the
free-tier tokens/day and per-minute quotas (concurrency 2 already produced 429s).

| Replicas | Throughput | Avg latency | P50 | P95 | P99 | Errors |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 18.8 req/s | 1307 ms | 1325 ms | 1617 ms | 1777 ms | 0% |
| 2 | 36.8 req/s | 670 ms | 575 ms | 1404 ms | 1498 ms | 0% |
| 4 | 69.4 req/s | 357 ms | 352 ms | 481 ms | 541 ms | 0% |

Two replicas delivered 1.95x throughput and four delivered 3.7x, with error rate
zero throughout. The sub-linear scaling at four replicas is consistent with a
shared CPU bottleneck in the embedding/search tier.

Average CPU/memory **per container** during the same 25-user runs (CPU percent
is relative to one core; values above 100% mean the container uses multiple
cores):

| Replicas | Embedding CPU / RAM | Gateway CPU / RAM | Retrieval CPU / RAM | Generation CPU / RAM |
|---:|---:|---:|---:|---:|
| 1 | 158.4% / 404.6 MB | 11.3% / 60.7 MB | 12.7% / 111.1 MB | 2.7% / 49.3 MB |
| 2 | 68.3% / 379.8 MB | 8.0% / 54.8 MB | 21.7% / 106.0 MB | 1.7% / 48.5 MB |
| 4 | 70.5% / 366.0 MB | 12.1% / 52.5 MB | 11.6% / 102.4 MB | 7.8% / 48.5 MB |

The embedding service is the dominant CPU consumer; adding replicas reduces
per-replica load while raising aggregate throughput. Qdrant stayed around 4-7%
CPU and 287 MB, Redis around 0.3-0.6% and 10 MB.

Single-replica scenario sweep (20 s per scenario):

| Users | Throughput | Avg latency | P95 latency |
|---:|---:|---:|---:|
| 1 | 11.6 req/s | 87.2 ms | 115.2 ms |
| 10 | 19.7 req/s | 505.8 ms | 570.4 ms |
| 25 | 18.8 req/s | 1312 ms | 1600 ms |
| 50 | 18.9 req/s | 2539 ms | 2810 ms |
| 100 | 18.6 req/s | 4906 ms | 5605 ms |

![Replica scaling](assets/load_replicas.png)

*Figure 6 - Throughput and latency versus online-service replicas (25 users).*

![Scenario sweep](assets/load_scenarios.png)

*Figure 7 - Throughput and latency versus concurrent users with one replica.*

![CPU and memory](assets/resources.png)

*Figure 8 - Average CPU and memory per replica for the embedding, gateway and
retrieval services.*

Throughput plateaus near 18-20 req/s while latency grows linearly from 10 to 100
users, which identifies the single embedding/search replica as the saturation
point. Scaling the online tiers removes that bottleneck. The externally hosted
LLM would normally be the next limit (rate limits and per-token latency), which
is why the mock is used for infrastructure scaling and reported separately.
Raw results are in `load-testing/results/`.

Run it yourself:

```bash
docker compose --profile load-testing up -d locust    # UI :8089
.\scripts\scale_bench.ps1 -Replicas 1,2,4 -Concurrency 25 -Duration 60
```

### 6.6 Fault tolerance results

`python scripts/fault_tolerance.py` was run against two retrieval replicas. All
six checks passed:

| Check | Result |
|-------|--------|
| Kill one retrieval replica | HTTP 200 from the survivor |
| Stop generation | gateway returned HTTP 503 (bounded retries) |
| Restart generation | gateway ready again |
| Invalid upload (`.exe`) | HTTP 415; ingestion stayed up |
| Duplicate folder ingest | second job skipped 3/3 documents |
| Irrelevant question | abstained (`llm_declined`) |

Online availability during offline ingestion was verified separately
(`scripts/availability_during_ingestion.py`): a forced re-index was started and
6 online queries were issued while it ran; all returned HTTP 200 (0% errors,
101.4 ms average). The full fault-injection console log is
`load-testing/results/reliability.log`. Unit tests additionally cover LoadBalancer
endpoint ejection, ingestion dedup/versioning, invalid-document rejection and
abstention logic.

## 7. Bottlenecks and trade-offs

| Stage | Bottleneck | Mitigation |
|-------|------------|------------|
| Embedding | CPU-bound transformer, model RAM | replicas + shared model volume + Redis embedding cache |
| Retrieval | Qdrant query latency, reranker CPU | replicas, top-k tuning, optional rerank, short cache |
| Generation | external LLM latency/rate limits, cost | replicas, timeout/retry, `LLM_MAX_RPM` throttle, fallback model, answer cache, abstain before LLM |
| Ingestion | parsing large PDFs, embedding batches | multiple workers, batching, per-document failure isolation |
| Storage | vector count growth | sharding, payload indexes, versioned deletion |
| Observability | metric cardinality | bounded path labels, request-ID log correlation |

The main quality trade-off is chunking: smaller chunks yield precise citations
and better context precision but can fragment answers and increase the number of
vectors; larger chunks improve recall but waste tokens and dilute precision.
Top-k has a similar effect on cost/latency. Reranking improves ranking quality at
the cost of an extra model and latency. Caching reduces cost and latency but can
serve stale answers for the TTL, so it is disabled during measurement.

## 8. Limitations

- The live deployment, scaling, fault-tolerance, observability and real Groq +
  Ragas results were measured. The free Groq tier caps tokens/day and throttles
  aggressively; four answerable requests were 429-limited during the full batch,
  and batch latency is dominated by backoff. A paid tier or local model is
  required for production throughput.
- The backend runs on a free-tier AWS `t3.micro` (1 GB RAM + 4 GB swap) with a
  lean profile; 4 GB is recommended for production without swap pressure. The
  Elastic IP and restart policies keep the URL stable across reboots; the recipe
  is in `docs/DEPLOYMENT.md`.
- The bundled corpus is a small, synthetic, self-consistent sample; official
  numbers must use the UBL snapshot.
- The mock LLM and hash fallback are for infrastructure testing only; they are
  reported separately from the real Groq/Ragas results.
- Single-node Compose Qdrant cannot demonstrate replication; the cluster example
  is provided but must be run on a cluster-capable host.
- No streaming responses and no OpenTelemetry/Tempo tracing; Grafana is exposed
  with an anonymous Viewer role for the demo, and the API is unauthenticated
  (demo-only).

## 9. Improvements and future work

- Enable Redis semantic caching and hybrid dense+sparse retrieval with a reranker
  as the default production configuration.
- Asynchronous ingestion through Kafka/RabbitMQ for higher durability and
  back-pressure; Kubernetes deployments with HPA per service.
- OpenTelemetry tracing with Tempo to correlate gateway → retrieval → LLM spans.
- CI/CD quality gates: fail a PR when Ragas faithfulness/recall regress beyond a
  threshold on the fixed 50-question set.
- Document versioning UI and automated corpus refresh from the UBL site.
- Stronger answer verification (claim-level NLI) and calibrated abstention.

## 10. Conclusion

RAGOps delivers a complete, containerized, observable RAG platform with
independently scalable ingestion, embedding, retrieval, generation and gateway
tiers. It includes de-duplicating incremental indexing, section-accurate
citations, strict abstention behaviour, cache layers, seven production alerts, a
provisioned Grafana dashboard, a 50-question evaluation set, Ragas/lexical
evaluation, Locust load tests, fault-tolerance checks and a reproducible offline
experiment harness. The live stack was deployed and measured: 1/2/4-replica
scaling improved throughput from 18.8 to 69.4 req/s, all six fault-tolerance
checks passed, all Prometheus targets were up, Loki/Grafana/Alertmanager were
healthy, and a real Groq LLM + Ragas run produced faithfulness 0.944,
relevancy 0.926, context precision/recall 1.000, answer correctness 0.856, and
10/10 correct abstentions on unanswerable/irrelevant questions. The system is
publicly reachable through live API and Grafana URLs; the free Groq tier remains
the main throughput constraint.

## Appendix A — Reproduction

```bash
cp .env.example .env
docker compose up --build -d
python scripts/seed_ingestion.py --path /data/sample
curl -s http://localhost:8080/query -H "Content-Type: application/json" \
  -d '{"question":"Does motor insurance cover flood damage?"}'
pytest -q
python scripts/offline_e2e.py
python scripts/offline_experiments.py
```

Production quality and scaling:

```bash
docker compose --profile eval run --rm evaluation python run_ragas.py --tag groq_baseline
docker compose --profile eval run --rm evaluation python run_experiments.py --top-k 3,5,10 --rerank both
.\scripts\scale_bench.ps1 -Replicas 1,2,4 -Concurrency 25 -Duration 60
python scripts/fault_tolerance.py
python scripts/warm_cache.py
.\scripts\start_tunnels.ps1
```

Set `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b`,
`RAGAS_LLM_PROVIDER=groq`, `RAGAS_LLM_MODEL=openai/gpt-oss-120b` and the API keys
in `.env`. On the free tier, set `LLM_MAX_RPM=6`, a fallback model and a long
answer-cache TTL; the daily quota can still limit a full Ragas batch.

## Appendix B — Validation performed in this repository

- `docker compose config --quiet` → valid.
- `compileall` over all Python packages → clean.
- 42 pytest tests → all passing (chunking, IDs, prompt/citations, abstention,
  schemas, load balancer, lexical metrics, ingestion dedup/versioning, generation
  service, short-query expansion, cached-request identity).
- YAML/JSON configuration files parsed successfully.
- Offline end-to-end smoke test and 15-configuration experiment matrix executed
  (results in `evaluation/results/`).
- Full Docker Compose stack deployed; ingestion (3 docs, 29 vectors), live
  queries with bge-small + Qdrant, and section-accurate citations verified.
- Live 50-question evaluation and top-k/rerank matrix executed
  (`evaluation/results/latest_live_mock.*`, `experiments_latest_live_*`).
- **Real Groq LLM + Ragas** 50-question run executed
  (`evaluation/results/latest_groq_baseline.*`): faithfulness 0.9444, relevancy
  0.9256, precision 1.0000, recall 1.0000, correctness 0.8556, 10/10 correct
  abstentions. The free tier 429-limited 4 answerable requests; batch latency is
  not representative. A hosted-model latency/abstention run is also recorded
  (`latest_groq_live_gptoss.*`).
- 1/2/4-replica load benchmark executed (`load-testing/results/replicas_*.json`)
  and the 1-replica baseline/light/moderate/high/peak sweep
  (`load-testing/results/scenario_*.json`).
- Fault tolerance: 6/6 checks passed.
- Observability: all Prometheus targets up (10/10 final; 11/11 during the fault test), Grafana healthy with both
  datasources and the RAGOps dashboard, Loki returning logs, Alertmanager
  healthy, and the Docker-stats exporter reporting per-service CPU/memory for
  every running container (16 series).
- Ragas 0.2.6 evaluation image built with compatible pins (LangChain 0.3.13,
  numpy 1.26.4, pyarrow 17.0.0); Ragas, LangChain, HuggingFace and metric
  constructors were import-validated inside the container, and the full real
  Ragas evaluation ran successfully.
- Live chat/API/Grafana are deployed on AWS EC2 with Caddy HTTPS and a Vercel
  frontend; see `docs/LIVE_URLS.md` and `docs/TEACHER_EVALUATION.md`. The hosted generator
  is Groq `gpt-oss-120b` with an `allam-2-7b` fallback, 6 RPM throttle and a
  pre-warmed 24 h answer cache. The chat UI is a 16 KB static nginx page that
  calls `/query` and renders citations/contexts.
