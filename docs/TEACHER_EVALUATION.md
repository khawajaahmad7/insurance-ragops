# Teacher evaluation guide - RAGOps

**Student:** __________________________  **Course:** Machine Learning Operations
**Assignment:** 03 - Building a Scalable RAG System with RAGOps

**GitHub repository:** <https://github.com/khawajaahmad7/insurance-ragops>

## Live demo (click these)

| Resource | URL |
|----------|-----|
| **Vercel chat (stable frontend)** | **https://insurance-ragops-chat.vercel.app/** |
| Direct chat on AWS | https://api.52.65.229.212.sslip.io/ |
| API / Swagger | https://api.52.65.229.212.sslip.io/docs |
| API query endpoint | https://api.52.65.229.212.sslip.io/query |
| Grafana dashboard (read-only) | https://grafana.52.65.229.212.sslip.io/d/ragops-overview |
| Grafana home | https://grafana.52.65.229.212.sslip.io |

The backend is a free-tier AWS EC2 `t3.micro` in `ap-southeast-2` with Caddy
automatic HTTPS (no tunnel password). Qdrant, Redis and the monitoring stack run
inside Docker on that VM; Vercel only hosts the chat frontend and proxies to
`https://api.52.65.229.212.sslip.io`. Grafana is an anonymous Viewer; no login
is required.

> If the AWS instance is stopped, the live link is unavailable until it is
> started. The Elastic IP is stable; the deployment recipe is in
> `docs/DEPLOYMENT.md`.
>
> Vercel Hobby has a short serverless timeout, so the sample questions are
> pre-warmed/cached. For an arbitrary uncached question, use the **direct AWS
> chat** at `https://api.52.65.229.212.sslip.io/` (no Vercel timeout).

## Suggested 5-minute walkthrough

1. **Grounded answer with citations.** Open the chat and ask:
   *"What risks are covered under the motor insurance policy?"*
   Show the answer, the citation card (Motor Policy, Section 2), the retrieved
   context panel and the latency/token metadata.
2. **Exclusions / conditional reasoning.** Ask:
   *"Does motor insurance cover damage caused by flooding, and under what
   conditions?"* The answer should mention the flood inclusion and the
   avoidable-water/consequential-loss exclusion.
3. **Cross-document comparison.** Ask:
   *"What is the difference between domestic and international travel insurance
   coverage?"* The citations should span Sections 2, 3 and 7 of the travel policy.
4. **Correct abstention and scope.** Ask:
   *"What is the price of Bitcoin today?"*, *"Does travel insurance cover damage
   to a spacecraft?"* or *"What is insurance?"*. The assistant should refuse
   with the scoped "insufficient information" response rather than hallucinate.
   (These probes are cached, so the result is immediate even on the free LLM
   tier.)
5. **Partial/multi-part answer.** Ask *"age and gender conditions"*. The
   assistant should answer the supported age rules (travel 1-75, 76-85 with
   loading; motor 18+) and explicitly state that no gender conditions are
   provided, instead of abstaining on the whole question.
5. **Observability.** Open the Grafana dashboard: throughput, P50/P95/P99,
   embedding/retrieval/LLM stage latency, token cost, ingestion outcomes,
   per-service CPU/memory and the Loki log panel.
6. **API.** Open `/docs` and show the OpenAPI endpoints (`/query`,
   `/query/batch`, `/ingest`, `/jobs`, `/stats`).

## Evidence included in the submission

### Real Groq LLM + Ragas (50 questions)

| Metric | Ragas |
|---|---:|
| Faithfulness | 0.9444 |
| Answer relevancy | 0.9256 |
| Context precision | 1.0000 |
| Context recall | 1.0000 |
| Answer correctness | 0.8556 |
| Correct abstention on unanswerable/irrelevant | 10/10 |
| False-answer rate on unanswerable/irrelevant | 0.0 |

The free Groq tier's 200k tokens/day cap rate-limited 4 answerable requests
during the batch; those are counted as over-abstentions. Successful-sample
Ragas scores are in `evaluation/results/latest_groq_baseline.*`.
Batch latency is not representative; sequential hosted requests measured
~0.4-1.5 s (cached ~45 ms locally).

### Scalability (mock LLM, to isolate infrastructure)

| Replicas | Throughput | Avg latency | P95 | Errors |
|---:|---:|---:|---:|---:|
| 1 | 18.8 req/s | 1307 ms | 1617 ms | 0% |
| 2 | 36.8 req/s | 670 ms | 1404 ms | 0% |
| 4 | 69.4 req/s | 357 ms | 481 ms | 0% |

Artifacts: `load-testing/results/replicas_*.json`, `scenario_*.json`.

### Reliability and operations

- Fault tolerance: 6/6 checks (replica kill, LLM outage -> graceful 503,
  invalid upload -> 415, duplicate ingestion skipped, irrelevant question
  abstained). Full console log: `load-testing/results/reliability.log`.
- Online availability during ingestion: 6/6 queries returned HTTP 200 while a
  forced re-index ran.
- Observability: all Prometheus targets up, per-service CPU/memory exporter,
  seven alert rules, Grafana + Loki healthy.
- 42 automated tests, Ruff clean, `docker compose config` valid.

## Architecture in one paragraph

Two independent pipelines share one Qdrant collection and one embedding model.
Offline: ingestion API -> Redis queue -> stateless workers -> parse/clean/
section-aware chunk -> bge-small embeddings -> Qdrant upsert with SHA-256
dedup/versioning. Online: chat UI -> Traefik -> gateway -> retrieval (query
embedding + Qdrant + optional rerank) -> abstention gate -> generation (Groq
LLM, citations, timeout/retry/fallback) -> answer with source references.
Prometheus/Grafana/Loki/Alertmanager and a Docker-stats exporter provide
observability; services scale independently with Traefik and DNS round-robin.

## Source map

| Area | Files |
|------|-------|
| Chat UI | `services/chat-ui/index.html` |
| Gateway / caching / abstention | `services/gateway/app.py` |
| Retrieval | `services/retrieval/app.py`, `services/common/qdrant_store.py` |
| Generation / LLM fallback | `services/generation/*` |
| Ingestion / workers | `services/ingestion/*`, `services/common/chunking.py` |
| Compose / scaling | `docker-compose.yml`, `monitoring/` |
| Evaluation | `evaluation/`, `scripts/offline_*`, `scripts/warm_cache.py` |
| Load / fault tests | `load-testing/`, `scripts/fault_tolerance.py`, `scripts/availability_during_ingestion.py` |
| Report / docs | `docs/TECHNICAL_REPORT.md`, `docs/ARCHITECTURE.md`, `docs/API.md` |

## Notes and honest limitations

- The demo uses Groq `openai/gpt-oss-120b` with an `allam-2-7b` fallback, a
  6 req/min limiter and a 24 h cache because the free tier rate-limited the
  original `qwen/qwen3.8-27b` quality run. The Ragas table above is from the
  qwen run; the hosted model produces comparable answers in the sample tests.
- The sample corpus is synthetic and self-consistent; the UBL downloader is
  included for the official snapshot.
- The mock-LLM results are reported separately and are not used as a quality
  claim.
- The backend runs on a free-tier AWS `t3.micro` with Caddy TLS and a Vercel
  frontend. It restarts automatically on reboot; the Elastic IP is stable.
