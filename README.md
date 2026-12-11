# RAGOps — A Scalable Insurance RAG System

**GitHub:** <https://github.com/khawajaahmad7/insurance-ragops>

A production-oriented Retrieval-Augmented Generation (RAG) system for an
**Insurance Policy Question-Answering** assistant (coverage, exclusions,
eligibility and claim procedures). It goes beyond a chatbot: every stage of the
pipeline is independently containerized and scalable, instrumented with
Prometheus metrics, shipped to Grafana Loki, evaluated with Ragas, load-tested
with Locust, and exercised with fault-tolerance checks.

> **Dataset:** the repository ships a small, internally consistent sample corpus
> in `data/sample` so everything is reproducible offline. Use
> `scripts/download_dataset.py` to fetch the instructor-approved **UBL Insurers
> policy wordings** snapshot before the official submission (see
> [Dataset](#dataset)).

---

## Contents

- [Architecture](#architecture)
- [Services and ports](#services-and-ports)
- [Quick start](#quick-start)
- [Live demo](#live-demo)
- [Ingesting documents](#ingesting-documents)
- [Asking questions](#asking-questions)
- [Independent scaling](#independent-scaling)
- [Monitoring and logging](#monitoring-and-logging)
- [RAG evaluation](#rag-evaluation)
- [Load testing](#load-testing)
- [Reliability and fault tolerance](#reliability-and-fault-tolerance)
- [Tests](#tests)
- [Repository layout](#repository-layout)
- [Configuration](#configuration)
- [Security notes](#security-notes)
- [Limitations and next steps](#limitations-and-next-steps)
- [Deployment and hosting](docs/DEPLOYMENT.md)
- [Live URLs](docs/LIVE_URLS.md)

---

## Architecture

Two independently deployable pipelines share one Qdrant collection and the exact
same embedding model and preprocessing.

```mermaid
flowchart LR
    subgraph Offline["Offline ingestion pipeline"]
        D[Policy PDF / TXT] --> P[Ingestion API]
        P --> Q[(Redis queue)]
        Q --> W1[Worker 1]
        Q --> W2[Worker N]
        W1 --> C[Parse + chunk]
        W2 --> C
        C --> E[Embedding service<br/>bge-small-en-v1.5]
        E --> QD[(Qdrant<br/>vectors + metadata)]
    end

    subgraph Online["Online query pipeline"]
        U[User / teacher] --> CUI[Chat UI]
        CUI --> T[Traefik edge LB]
        T --> G[Gateway replicas]
        G --> R[Retrieval replicas]
        R --> E2[Embedding replicas]
        E2 --> QD
        R --> G
        G --> GEN[Generation replicas]
        GEN --> LLM[LLM API<br/>Groq / OpenAI / Gemini]
        G -->|answer + citations| U
    end

    subgraph Observability["Observability"]
        PR[Prometheus] -.scrape.-> G & R & GEN & E & W1 & QD
        LO[Loki] <- PT[Promtail] <- logs
        GR[Grafana] --- PR & LO
        PR --> AM[Alertmanager]
    end
```

**Online request lifecycle**

1. `POST /query` arrives at Traefik, which load-balances across gateway replicas.
2. The gateway checks the Redis answer cache (optional), then calls a retrieval
   replica selected by client-side round-robin over Docker DNS records.
3. Retrieval embeds the question (same model as indexing), searches Qdrant,
   optionally reranks with a cross-encoder, and returns chunks with page /
   section metadata.
4. The gateway abstains immediately if the top similarity score is below the
   threshold or too few chunks were retrieved. Otherwise it calls generation.
5. Generation constructs a citation-aware prompt, enforces a bounded timeout and
   retries, calls the LLM, parses `[n]` citations, detects the
   `INSUFFICIENT_CONTEXT` sentinel and returns a structured answer.
6. Every service emits JSON logs (with request IDs) and Prometheus metrics.

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for the component contracts,
data model and scaling/failure analysis.

---

## Services and ports

| Service | Image / build | Port | Scaling strategy |
|---------|---------------|------|------------------|
| `traefik` | `traefik:v3.6` | `8080` → gateway/chat, `8081` dashboard | Edge load balancer |
| `chat-ui` | `nginx:1.27-alpine` | `8080/` | Static chat interface (calls `/query`) |
| `gateway` | `services/gateway` | 8000 (internal) | Multiple replicas behind Traefik |
| `retrieval` | `services/retrieval` | 8002 | Multiple replicas (DNS round-robin) |
| `generation` | `services/generation` | 8003 | Multiple replicas |
| `embedding` | `services/embedding` | 8001 | Multiple replicas (shared model cache) |
| `ingestion-api` | `services/ingestion` | 8004 (internal) | Multiple API replicas |
| `ingestion-worker` | `services/ingestion` | 8005 metrics | Multiple workers (Redis queue) |
| `qdrant` | `qdrant/qdrant:v1.12.4` | `6333`, `6334` | Sharding / replication (cluster) |
| `redis` | `redis:7.4-alpine` | 6379 (internal) | Cache + queue |
| `prometheus` | `prom/prometheus` | `9090` | Independent stack |
| `grafana` | `grafana/grafana` | `3000` | Independent stack |
| `loki` / `promtail` | `grafana/loki` / `grafana/promtail` | 3100 | Independent stack |
| `alertmanager` | `prom/alertmanager` | `9093` | Alert routing |
| `docker-exporter` | `services/docker-exporter` | 9101 (internal) | Per-service CPU / memory via Docker Engine API |
| `locust` | `locustio/locust` | `8089` | Profile `load-testing` |
| `evaluation` | `evaluation/Dockerfile` | – | Profile `eval`, parallel workers |

## Quick start

### Prerequisites

- Docker Desktop / Docker Engine with Compose v2
- ~8 GB free RAM (the embedding model is cached in the `model_cache` volume)
- Optional: a Groq, OpenAI or Gemini API key. **The default `LLM_PROVIDER=mock`
  runs without any key** so the infrastructure can be demonstrated first.

### Deploy

```bash
cp .env.example .env
# edit .env if you want a real LLM:
#   LLM_PROVIDER=groq
#   LLM_API_KEY=gsk_...
#   LLM_MODEL=llama-3.1-8b-instant

docker compose up --build -d
```

After `up` returns, allow a few seconds for Traefik/Docker discovery and wait
until `curl http://localhost:8080/ready` returns `200` before sending queries
(the first embedding start can also take longer while the model downloads).

The first build downloads the Python dependencies and the first start downloads
`BAAI/bge-small-en-v1.5` (~130 MB). If the model cannot be downloaded, the
embedding service logs a warning and falls back to a deterministic hash embedder
when `EMBEDDING_ALLOW_FALLBACK=true` (useful for offline demos — quality is
degraded and must be reported separately). Hash embeddings produce much lower
cosine scores than bge; when using the fallback set `SCORE_THRESHOLD=0` and
`ABSTAIN_MIN_SCORE=0` (and remember that abstention then relies on the LLM).

### Endpoints after deployment

| URL | Purpose |
|-----|---------|
| <http://localhost:8080/> | Chat interface |
| <http://localhost:8080/query> | REST API (Traefik → gateway replicas) |
| <http://localhost:8080/docs> | OpenAPI / Swagger UI |
| <http://localhost:8080/ready> | Gateway readiness (checks retrieval + generation) |
| <http://localhost:3000> | Grafana (anonymous Viewer; admin credentials in `.env`) |
| <http://localhost:9090> | Prometheus |
| <http://localhost:9093> | Alertmanager |
| <http://localhost:8081> | Traefik dashboard |
| <http://localhost:6333/dashboard> | Qdrant UI |
| <http://localhost:8089> | Locust UI (Profile `load-testing`) |

Grafana is pre-provisioned with the **“RAGOps – Production RAG”** dashboard and
Prometheus + Loki datasources. These local endpoints were verified against a
running deployment (all Prometheus targets up: 10/10 final, 11/11 during the
two-replica fault test; Grafana/Loki/Alertmanager healthy).

> For a permanent deployment, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
> (Linux VM + TLS, or a named Cloudflare tunnel).

## Live demo

Deployed on **AWS EC2** (`ap-southeast-2`, free-tier `t3.micro`, Elastic IP)
behind **Caddy** automatic HTTPS, with a **Vercel** frontend:

| Resource | URL |
|----------|-----|
| **Chat (Vercel)** | **<https://insurance-ragops-chat.vercel.app/>** |
| Direct chat on AWS | <https://api.52.65.229.212.sslip.io/> |
| API query | <https://api.52.65.229.212.sslip.io/query> |
| Swagger | <https://api.52.65.229.212.sslip.io/docs> |
| Grafana (anonymous Viewer) | <https://grafana.52.65.229.212.sslip.io/d/ragops-overview> |
| GitHub | <https://github.com/khawajaahmad7/insurance-ragops> |

No tunnel password is required; both the API and Grafana use Let's Encrypt
certificates. The Elastic IP is stable. Details are in
[docs/LIVE_URLS.md](docs/LIVE_URLS.md) and
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

The demo generator is Groq `openai/gpt-oss-120b` with an `allam-2-7b` fallback,
a 6 requests/minute limiter and a 24 h answer cache. The eight sample questions
are pre-warmed, so repeated demo queries return in ~45 ms locally (plus tunnel
overhead) even if the free Groq quota is temporarily exhausted.

## Ingesting documents

The sample corpus is mounted at `/data/sample` inside the containers.

```bash
# host Python needs httpx: pip install httpx
python scripts/seed_ingestion.py --path /data/sample
```

Or call the API directly:

```bash
curl -s -X POST http://localhost:8080/ingest/folder \
  -H "Content-Type: application/json" \
  -d '{"path":"/data/sample","force":false,"recursive":true}'
# -> {"job_id":"...","status":"queued","files":3}
curl -s http://localhost:8080/jobs/<job_id>
```

Upload files:

```bash
curl -s -X POST http://localhost:8080/ingest \
  -F "files=@data/sample/motor_insurance_policy.md"
```

Ingestion guarantees:

- SHA-256 de-duplication (Redis + a Qdrant payload lookup) prevents duplicate
  vectors even across workers.
- Re-uploading changed content for the same source deletes the old version and
  indexes the new one (incremental versioning).
- Invalid / empty / unsupported files fail the individual document and are
  logged; the worker and the rest of the job keep going.
- Ingestion runs asynchronously in `ingestion-worker` replicas, so the online
  pipeline stays available during indexing.

## Asking questions

```bash
curl -s -X POST http://localhost:8080/query \
  -H "Content-Type: application/json" \
  -d '{"question":"Does motor insurance cover damage caused by flooding?"}'
```

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8080/query `
  -ContentType "application/json" `
  -Body '{"question":"What documents are required to submit a motor insurance claim?"}'
```

Example response shape:

```json
{
  "request_id": "b8c0...",
  "question": "Does motor insurance cover damage caused by flooding?",
  "answer": "Flood and inundation are covered as natural calamities under the comprehensive policy ... [1]",
  "citations": [
    {"index": 1, "title": "Motor Insurance Policy Wording", "page": 1,
     "section": "Section 5: Flood and Water Damage", "source": "data/sample/motor_insurance_policy.md", "score": 0.71}
  ],
  "contexts": [ ... retrieved chunks ... ],
  "abstained": false,
  "abstain_reason": null,
  "retrieved": 5,
  "usage": {"prompt_tokens": 812, "completion_tokens": 64, "total_tokens": 876, "cost_usd": 0.000046},
  "provider": "groq",
  "model": "llama-3.1-8b-instant",
  "cached": false,
  "timings": {"retrieval_ms": 31.2, "embed_ms": 8.1, "search_ms": 4.4,
              "generation_ms": 612.5, "llm_ms": 608.0, "total_ms": 650.1}
}
```

Full API reference: **[docs/API.md](docs/API.md)**.

## Independent scaling

Every stateless service has its own image and no host port conflicts; Traefik
load-balances gateway replicas and the gateway/retrieval round-robin over Docker
DNS for the other services.

```bash
# scale the online path
docker compose up -d --scale gateway=4 --scale retrieval=4 --scale generation=4 --scale embedding=2

# scale ingestion workers independently
docker compose up -d --scale ingestion-worker=8
```

Prometheus uses `dns_sd_configs`, so new replicas are scraped automatically.
The gateway’s dependency client (`services/common/http.py`) resolves all A
records, round-robins requests and ejects failed endpoints for a cooldown.

Qdrant sharding/replication is enabled by setting `QDRANT_CLUSTER_ENABLED=true`
plus `QDRANT_SHARD_NUMBER` / `QDRANT_REPLICATION_FACTOR`; the collection is
created with those settings on startup. See
`qdrant/cluster/docker-compose.cluster.yml` and
`qdrant/cluster/README.md`.

## Monitoring and logging

- **Metrics** (Prometheus): request throughput, P50/P95/P99 HTTP latency,
  per-stage latency (embedding, retrieval, rerank, LLM), error rate, token
  consumption, estimated LLM cost, ingestion throughput/outcomes, Qdrant vector
  count and query latency, cache hit/miss, abstention reasons, and per-service
  CPU/memory. The small `docker-exporter` reads `docker stats` through the
  Docker socket because cAdvisor cannot read Docker Desktop's overlay metadata;
  the dashboard shows one series per Compose service.
- **Dashboards** (Grafana): the provisioned dashboard combines service health,
  latency distributions, pipeline stages, tokens/cost, ingestion, resources and
  a Loki log panel.
- **Logs** (Loki): every service emits single-line JSON on stdout with
  `timestamp`, `level`, `service`, `request_id`, `event`, latency and retrieved
  document IDs. Promtail ships them via Docker service discovery. No API keys or
  request bodies containing secrets are logged.
- **Alerts** (Prometheus → Alertmanager), at least three:
  `ServiceDown`, `HighErrorRate`, `HighLatencyP95`, plus `LLMProviderFailures`,
  `HighAbstentionRate`, `IngestionFailures`, `QdrantCollectionEmpty`.

Useful LogQL queries:

```logql
{service="gateway"} | json | level="error"
{service=~"retrieval|generation"} | json | event="document_indexed"
sum by (service) (rate({service=~".+"} | json [5m]))
```

Useful PromQL:

```promql
sum by (service) (rate(ragops_http_requests_total[1m]))
histogram_quantile(0.95, sum by (le, service) (rate(ragops_http_request_duration_seconds_bucket[5m])))
sum(rate(ragops_llm_tokens_total[5m]))
sum(rate(ragops_ingestion_chunks_total[5m]))
```

## RAG evaluation

The evaluation dataset contains **50 questions** with manually verified
reference answers and source references: 15 simple factual, 10 complex and
conditional, 10 cross-document, 5 exclusions/limitations, 5 unanswerable and 5
irrelevant (`evaluation/dataset/qa.jsonl`). See
**[docs/DATASET.md](docs/DATASET.md)**.

```bash
# Ragas + lexical metrics + abstention accuracy + latency
docker compose --profile eval run --rm evaluation python run_ragas.py --tag baseline

# query-time experiment matrix (top-k 3/5/10 × rerank on/off)
docker compose --profile eval run --rm evaluation python run_experiments.py --top-k 3,5,10 --rerank both

# chunk size/overlap matrix (re-indexes each configuration)
.\scripts\run_chunk_experiments.ps1 -ChunkSizes 256,512,1024 -Overlaps 0,10,20
```

Ragas requires a judge LLM (`RAGAS_LLM_API_KEY`, plus `RAGAS_LLM_PROVIDER` /
`RAGAS_LLM_MODEL`). Without a key the script falls back to deterministic
lexical metrics and records the reason. Correct abstention is reported
separately for answerable vs. unanswerable/irrelevant questions.

### Measured result: offline deterministic smoke test

`scripts/offline_e2e.py` runs the **real** ingestion, chunking, Qdrant search,
prompt, citation and abstention code in-process with in-memory Qdrant, the
deterministic hash embedder and the mock LLM (no network/Docker). It validates
the pipeline mechanics and produces a reproducible artifact:

| Metric | Value |
|---|---:|
| Faithfulness | 0.9670 |
| Answer relevancy | 0.2470 |
| Context precision | 0.2800 |
| Context recall | 0.7602 |
| Answer correctness | 0.3418 |
| Abstention accuracy (50 Q) | 1.0000 |
| Answerable answered | 1.0000 |
| Unanswerable/irrelevant abstained | 1.0000 |
| Avg / P95 latency | 42.9 ms / 77.3 ms |

> These are **lexical metrics from a mock/hash pipeline**, not Ragas scores for
> the deployed bge + hosted-LLM system.

### Measured result: real Groq LLM + Ragas (50 questions)

Hosted generation uses Groq `openai/gpt-oss-120b` (fallback `allam-2-7b`) with
real `bge-small` embeddings and Qdrant. The recorded Ragas quality run used
`qwen/qwen3.8-27b` for generation and as the judge; it is fast and follows the
citation instructions well, but its free daily token quota was exhausted during
the run, so the hosted demo uses `gpt-oss-120b`.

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

Interpretation:

- **All 10 unanswerable/irrelevant questions abstained** with a real LLM (0%
  false-answer rate), including “Bitcoin” and “spacecraft” probes.
- 36 of 40 answerable questions were answered; the 4 gaps were free-tier **429**
  rate limits after retries (the gateway returns a graceful `503`, which the
  evaluator counts as an abstention), not retrieval or prompt failures.
- Ragas scores are computed over the successful samples. Context precision and
  recall are perfect on this small corpus; correctness is 0.856.
- The batch latency in that run (12.3 s avg / 42.7 s P95) is dominated by Groq
  429 backoff and is **not** representative. Sequential hosted requests measured
  ~0.4–1.5 s; a pre-warmed cached answer returns in ~45 ms locally (plus tunnel
  overhead).
- Artifacts: `evaluation/results/latest_groq_baseline.*` (Ragas) and
  `latest_groq_live_gptoss.*` (real-LLM latency/abstention run).

### Infrastructure-only mock run

To separate infrastructure behaviour from external LLM limits, the same 50
questions were also run with the key-free mock generator (real bge + Qdrant;
caches disabled):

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
| Avg / P50 / P95 latency | 138.6 / 135.9 / 189.5 ms |

Mock top-k/rerank matrix (infrastructure only):

| Config | Context precision | Context recall | Correctness | Avg latency |
|---|---:|---:|---:|---:|
| top-k 3 | 0.5750 | 0.8905 | 0.4319 | 151 ms |
| top-k 5 | 0.4450 | 0.9096 | 0.4026 | 173 ms |
| top-k 10 | 0.3025 | 0.9452 | 0.3346 | 144 ms |
| top-k 5 + cross-encoder rerank | 0.4800 | 0.9259 | 0.3932 | 7665 ms |

> The mock generator cannot judge topical relevance (hence the low abstention on
> unanswerable/irrelevant probes). These numbers isolate retrieval/SLO
> behaviour; the real LLM table above is the quality result. Reranking improved
> precision/recall but cost ~7.5 s/query on CPU.

## Load testing

Measured live with `load-testing/bench_replicas.py`, mock LLM, concurrency 25,
20 s per run:

| Replicas | Throughput | Avg latency | P95 latency | Error rate |
|---:|---:|---:|---:|---:|
| 1 | 18.8 req/s | 1307 ms | 1617 ms | 0% |
| 2 | 36.8 req/s | 670 ms | 1404 ms | 0% |
| 4 | 69.4 req/s | 357 ms | 481 ms | 0% |

Single-replica scenario sweep:

| Concurrent users | Throughput | Avg latency | P95 latency |
|---:|---:|---:|---:|
| 1 | 11.6 req/s | 87.2 ms | 115.2 ms |
| 10 | 19.7 req/s | 505.8 ms | 570.4 ms |
| 25 | 18.8 req/s | 1312 ms | 1600 ms |
| 50 | 18.9 req/s | 2539 ms | 2810 ms |
| 100 | 18.6 req/s | 4906 ms | 5605 ms |

Throughput scales ~1.95x with 2 replicas and ~3.7x with 4 replicas; the single
replica saturates on embedding/search CPU, which is why latency grows linearly
beyond 10 concurrent users. Raw JSON is in `load-testing/results/`.

### Running the load tests

```bash
# web UI
docker compose --profile load-testing up -d locust      # http://localhost:8089

# headless scenario
docker compose --profile load-testing run --rm locust \
  -f /mnt/locust/locustfile.py --host http://gateway:8000 \
  --headless -u 50 -r 5 -t 3m --csv /mnt/locust/results/high

# compare 1 / 2 / 4 replicas (scales compose, runs the closed-loop bench)
.\scripts\scale_bench.ps1 -Replicas 1,2,4 -Concurrency 25 -Duration 60
```

These scaling numbers use the mock LLM to isolate infrastructure; real-LLM
throughput on the free Groq tier is dominated by external rate limits (see
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)). Report mock and real end-to-end
results separately. See `load-testing/README.md`.

## Reliability and fault tolerance

```powershell
python scripts/fault_tolerance.py
```

Exercises: kill a retrieval replica, stop generation (expect a graceful
`502/503`), reject an invalid upload, de-duplicate a re-ingested folder, and
abstain on an irrelevant question. Results are printed as PASS/FAIL.

Online availability during offline ingestion was also verified
(`scripts/availability_during_ingestion.py`): while a forced re-index ran, 6/6
online queries returned HTTP 200 with an average latency of 101.4 ms and zero
errors.

The live run passed **6/6 checks**; the console log is
`load-testing/results/reliability.log`. Observability was verified live with
`scripts/verify_observability.py`: **all Prometheus targets up** (10/10 final,
11/11 during the two-replica fault test), per-service CPU/memory series for every
container via `docker-exporter`, Grafana healthy with both datasources
and the RAGOps dashboard, Loki returning
structured logs, and Alertmanager healthy with no firing alerts.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

The suite currently contains **42 tests** covering cleaning/chunking, stable IDs
and de-duplication, prompt construction, citation parsing, abstention detection,
schemas, load-balancer rotation/ejection, lexical metrics, the ingestion
pipeline (index → skip duplicate → version update → reject invalid) and the
generation service (mock provider, citations, abstention, readiness).

## Repository layout

```
.
├── docker-compose.yml              # full stack (scalable + observability)
├── .env.example                    # all configuration, no secrets committed
├── services/
│   ├── common/                     # config, JSON logging, metrics, middleware,
│   │                               #   DNS load-balancing HTTP client, Qdrant
│   │                               #   wrapper, chunking, IDs, schemas, Redis
│   ├── embedding/                  # bge-small REST embedding service
│   ├── retrieval/                  # Qdrant search + optional cross-encoder rerank
│   ├── generation/                 # prompt, providers, citations, abstention
│   ├── ingestion/                  # parsers, pipeline, API, async workers
│   ├── gateway/                    # orchestration, caching, abstention, batch API
│   ├── chat-ui/                    # static chat interface (nginx)
│   └── docker-exporter/            # per-service CPU/memory via Docker Engine API
├── monitoring/
│   ├── prometheus/                 # scrape config + alert rules
│   ├── grafana/                    # datasources + provisioned dashboard
│   ├── loki/  promtail/            # centralized logging
│   ├── alertmanager/
│   └── qdrant-cluster/             # optional 3-node sharding/replication demo
├── evaluation/
│   ├── dataset/qa.jsonl            # 50 reference questions + answers
│   ├── run_ragas.py                # Ragas + lexical + abstention evaluation
│   ├── run_experiments.py          # top-k / rerank experiment matrix
│   └── results/                    # mock, offline and real Groq/Ragas results
├── load-testing/                       # Locust + replica benchmark
├── scripts/                        # dataset download, seeding, scaling,
│                                   #   chunk experiments, fault injection,
│                                   #   offline demo, cache warm, tunnels
├── data/sample/                    # internally consistent sample corpus
├── tests/                          # 42 unit/integration tests
└── docs/                           # architecture, API, dataset, report,
                                    #   operations, live URLs, deployment
```

## Configuration

All settings are environment variables (see `.env.example`). Important ones:

| Variable | Default | Meaning |
|----------|---------|---------|
| `LLM_PROVIDER` | `mock` | `mock`, `groq`, `openai`, `gemini`, `custom` |
| `LLM_API_KEY` | – | Provider key (never logged) |
| `LLM_MODEL` | `openai/gpt-oss-120b` | Groq model id used by the live demo |
| `LLM_MAX_RPM` | `6` | Client-side LLM requests/minute (0 disables) |
| `LLM_FALLBACK_MODELS` | `allam-2-7b` | Comma-separated fallback models on 404/429/5xx |
| `RAGAS_LLM_MODEL` | `openai/gpt-oss-120b` | Judge model for Ragas |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | Open-source embedding model |
| `EMBEDDING_ALLOW_FALLBACK` | `true` | Fall back to hash embeddings if download fails |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `512` / `64` | Token chunking parameters |
| `DEFAULT_TOP_K` | `5` | Retrieval depth |
| `ABSTAIN_MIN_SCORE` | `0.30` | Cosine threshold for abstention |
| `RERANK_ENABLED` | `false` | Cross-encoder reranking |
| `ANSWER_CACHE_TTL_S` | `3600` | Redis answer cache TTL |
| `QDRANT_CLUSTER_ENABLED` | `false` | Enable shards/replication |
| `QDRANT_SHARD_NUMBER` / `QDRANT_REPLICATION_FACTOR` | `2` / `1` | Cluster settings |

## Security notes

- Secrets arrive through environment variables/`.env` (git-ignored); nothing is
  baked into images. Swap to Docker secrets or a vault for production.
- Logs never include `LLM_API_KEY` or other credentials.
- Uploads are restricted to configured extensions and size; folder ingestion is
  restricted to `INGEST_ALLOWED_ROOTS` (default `/data`).
- CORS is permissive for the demo; tighten it for production and terminate TLS
  at the edge.
- Grafana is exposed with an **anonymous Viewer** role for the live dashboard;
  the admin password is set in `.env`. Disable anonymous access
  (`GF_AUTH_ANONYMOUS_ENABLED=false`) for a private deployment.
- The public API is unauthenticated for the course demo. Add authentication and
  rate limiting before using it for real workloads; the Groq key itself is never
  exposed by any endpoint.

## Limitations and next steps

- The backend runs on a free-tier AWS `t3.micro` (1 GB RAM + 4 GB swap) with a
  lean profile; this is enough for the demo but not for production traffic.
  Resize to a 4 GB VM for the full stack without swap pressure. The Elastic IP
  and restart policies keep the URL stable across reboots.
- The free Groq tier enforces a 200k tokens/day limit per model and aggressive
  per-minute limits. The hosted demo uses `LLM_MAX_RPM=6`, a fallback model and
  a 24 h answer cache; evaluated batches can still see 429-driven abstentions.
  Use a paid tier or a locally hosted model for production traffic.
- The bundled corpus is a self-consistent sample; replace it with the
  instructor-approved UBL snapshot for official evaluation.
- `mock` LLM and hash-embedding results demonstrate infrastructure, not semantic
  quality; they are reported separately from the real Groq/Ragas results.
- Possible extensions: Redis semantic caching, hybrid dense+sparse search,
  Kafka-based ingestion, OpenTelemetry/Tempo tracing, Kubernetes + HPA, CI/CD
  quality gates (a CI workflow is included as a starting point).

## Documentation

- [Architecture and design](docs/ARCHITECTURE.md)
- [REST API reference](docs/API.md)
- [Dataset and reference questions](docs/DATASET.md)
- [Technical report](docs/TECHNICAL_REPORT.md)
- [Operations runbook](docs/OPERATIONS.md)
- [Deployment and hosting](docs/DEPLOYMENT.md)
- [AWS/Linux cloud deploy kit](deploy/cloud/README.md)
- [Vercel frontend](deploy/vercel/README.md)
- [Live URLs](docs/LIVE_URLS.md)
- [Teacher evaluation guide](docs/TEACHER_EVALUATION.md)
- [Repository structure](docs/REPOSITORY_STRUCTURE.md)
- [Submission checklist](docs/SUBMISSION_CHECKLIST.md)

## Submission bundle

- `SUBMISSION.md` - teacher-facing summary.
- `submission/MLOPS_ASS03_submission.zip` - source, configs, results and docs.
- `submission/EMAIL_TO_TEACHER.md` - ready-to-send email text.
- `submission/README_FIRST.md` - upload instructions and live links.
