# Submission checklist

This maps each requirement to the implementation and states what was validated
in the authoring environment.

**Environment note:** The full Compose stack is deployed and exercised on
Docker. Live ingestion, real Groq LLM queries, a full Ragas evaluation,
1/2/4-replica scaling, fault-tolerance and observability were measured. The API
and Grafana are deployed on AWS with Caddy HTTPS and a Vercel frontend (see
`docs/LIVE_URLS.md`). The free Groq tier's 200k tokens/day cap caused four
rate-limited answerable requests and inflated batch latency; this is documented
in the report. Artifacts are in `evaluation/results/` and `load-testing/results/`.

## Deliverables

| Requirement | Artifact | Status |
|-------------|----------|--------|
| GitHub repository with source, diagram, Dockerfiles, Compose | this repository; `docs/ARCHITECTURE.md` | ready (initialize/push) |
| README with install/deploy, API, dataset, reference answers | `README.md`, `docs/API.md`, `docs/DATASET.md`, `evaluation/dataset/qa.jsonl` | done |
| Grafana dashboard + monitoring/logging URL | `monitoring/grafana/`, `monitoring/prometheus/`, `monitoring/loki/`; live URL in `docs/LIVE_URLS.md` | deployed; public Grafana dashboard live |
| Load scripts and results | `load-testing/`, `scripts/scale_bench.ps1`, `load-testing/results/` | measured live (mock LLM for infrastructure) |
| Automated RAG evaluation scripts/results | `evaluation/`, `evaluation/results/` | offline, mock and full real Groq + Ragas results shipped |
| Technical report | `docs/TECHNICAL_REPORT.md` | done (live LLM/Ragas/scaling/fault/observability results included) |
| Live demonstration | `docker compose up --build -d` | deployed; public chat + API + Grafana URLs in `docs/LIVE_URLS.md` |
| Browser chat interface | `services/chat-ui/index.html` (`chat-ui` Compose service) | live at the API tunnel root |
| Submission bundle | `submission/MLOPS_ASS03_submission.zip` + `submission/EMAIL_TO_TEACHER.md` | ready to upload/send |

## Architecture / engineering requirements

| Requirement | Where |
|-------------|-------|
| Two independently deployable pipelines sharing Qdrant/embedding | `docker-compose.yml`, `services/ingestion/*`, `services/gateway/*`, `services/common/*` |
| Offline: parse, clean, chunk, embed, index metadata | `services/ingestion/parsers.py`, `pipeline.py`, `services/common/chunking.py` |
| Incremental indexing without interrupting online | Redis queue + workers, versioned delete/upsert in `pipeline.py` |
| Prevent duplicates | SHA-256 + Redis + Qdrant payload lookup; deterministic point IDs |
| Query: embed, retrieve, prompt, LLM, citations | `services/retrieval/app.py`, `services/generation/*` |
| Abstain when unsupported | gateway score gate + `INSUFFICIENT_CONTEXT` handling |
| Record query time, errors, retrieval stats | metrics + JSON logs in every service; `/stats` |
| Independent scaling + LB | Traefik (gateway), DNS round-robin client (`common/http.py`), Redis queue (workers) |
| Qdrant persistence / sharding / replication | `qdrant_data` volume, `qdrant/cluster/`, `QDRANT_CLUSTER_ENABLED` |
| Health checks, timeouts, bounded retries, graceful failures | Docker healthchecks, `common/http.py`, `providers.py`, `/ready` endpoints |
| Secrets via env | `.env.example`; no secrets in images/logs |
| `docker compose up --build -d` | `docker-compose.yml` |

## Observability requirements

| Requirement | Where |
|-------------|-------|
| Request throughput, latency, P50/P95/P99 | `services/common/metrics.py`, Grafana dashboard |
| Embedding / retrieval / LLM stage latency | `ragops_stage_duration_seconds` |
| Error rate | `ragops_http_requests_total`, alert `HighErrorRate` |
| CPU / memory | `docker-exporter` scrape + dashboard |
| Token consumption / LLM cost | `ragops_llm_tokens_total`, `ragops_llm_cost_usd_total` |
| Ingestion throughput | `ragops_ingestion_chunks_total`, `ragops_ingestion_documents_total` |
| Qdrant stats | `ragops_qdrant_vectors`, Qdrant native `/metrics` |
| Structured logs, request IDs, doc IDs, no secrets | `common/logging.py`, `common/middleware.py`, service logs |
| Centralized logging | Promtail → Loki → Grafana |
| ≥3 alerts | `monitoring/prometheus/alerts.yml` (7 rules) |

## Dataset / evaluation requirements

| Requirement | Where |
|-------------|-------|
| Insurance QA (coverage, exclusions, eligibility, claims) | `data/sample/`, UBL downloader |
| 50 questions with verified answers/sources | `evaluation/dataset/qa.jsonl` (15/10/10/5/5/5) |
| Unanswerable + irrelevant abstention measured separately | `evaluation/eval_common.py` (`abstention_metrics`) |
| Ragas metrics + latency | `evaluation/run_ragas.py` |
| ≥3 parameters investigated | chunk size/overlap, top-k, rerank (offline results shipped; live script included) |
| Actual measured offline results | `evaluation/results/offline_smoke.*`, `offline_experiments.*` |

## Validation performed

```text
docker compose config --quiet          # valid
python -m compileall ...               # clean
ruff check ...                         # clean
pytest -q                              # 36 passed
docker compose up --build -d           # full stack deployed
python scripts/seed_ingestion.py       # 3 docs ingested, 29 vectors
python evaluation/run_ragas.py --no-ragas ...   # live 50-question run
python evaluation/run_experiments.py ...        # live top-k/rerank matrix
python scripts/verify_observability.py          # all targets up, Grafana/Loki/AM healthy
# docker-exporter exposes per-service CPU/memory for all running containers
python scripts/fault_tolerance.py               # 6/6 checks passed
python scripts/availability_during_ingestion.py # 6/6 online queries during re-index
load-testing/bench_replicas.py (1/2/4)              # 18.8 -> 69.4 req/s
python scripts/offline_e2e.py                   # executed, artifact shipped
python scripts/offline_experiments.py           # executed, artifact shipped
docker compose --profile eval run --rm evaluation python run_ragas.py --tag groq_baseline
# real Groq + Ragas: faithfulness .9444, relevancy .9256, correctness .8556,
# 10/10 correct abstentions (free-tier 429s documented)
python scripts/warm_cache.py                    # pre-warm sample demo answers
.\scripts\start_tunnels.ps1                     # publish API + Grafana URLs
```

## Optional re-run of the hosted-LLM evaluation

The full Ragas run consumed most of the free daily quota. To re-run after the
quota resets (or with a paid key):

```bash
# .env: LLM_PROVIDER=groq, LLM_MODEL=openai/gpt-oss-120b,
#      RAGAS_LLM_MODEL=openai/gpt-oss-120b, RAGAS_LLM_API_KEY=...
docker compose up -d --force-recreate generation gateway
docker compose --profile eval run --rm evaluation python run_ragas.py --tag groq_rerun
```

## GitHub submission

The repository is not initialized as a git repository in this workspace. To
submit:

```bash
git init
git add .
git commit -m "RAGOps: scalable insurance RAG with observability and evaluation"
git remote add origin <your-repo-url>
git push -u origin main
```

Do not commit `.env`, model caches, downloaded PDFs, or large result artifacts.
