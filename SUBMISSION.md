# RAGOps - Assignment 03 submission

**Student:** __________________________  **Course:** Machine Learning Operations

**GitHub repository:** <https://github.com/khawajaahmad7/insurance-ragops>

## Live evaluation links

- **Vercel chat:** https://insurance-ragops-chat.vercel.app/
- **Direct chat on AWS:** https://api.52.65.229.212.sslip.io/
- **API docs:** https://api.52.65.229.212.sslip.io/docs
- **Grafana dashboard (read-only):** https://grafana.52.65.229.212.sslip.io/d/ragops-overview
- **Hosting:** AWS EC2 `ap-southeast-2` (free-tier `t3.micro`), Caddy HTTPS via `sslip.io`, Vercel frontend.

The chat UI is the primary demo: ask a policy question and inspect the answer,
source citations, retrieved context, latency and token metadata. Ask
"What is the price of Bitcoin today?" or "Does travel insurance cover damage to
a spacecraft?" to see correct abstention.

## What is included

- Complete source for the separately scalable ingestion and query pipelines.
- Qdrant, bge-small embeddings, Groq LLM, Redis cache/queue, FastAPI services.
- Docker Compose stack with Traefik, Prometheus, Grafana, Loki, Alertmanager and
  a per-service CPU/memory exporter.
- 50-question insurance QA dataset, Ragas + lexical evaluation, experiment and
  load-test harnesses, fault-tolerance and availability scripts.
- Measured results in `evaluation/results/` and `load-testing/results/`.
- Technical report, architecture, API, dataset, deployment, operations and
  teacher evaluation guide in `docs/`.

## Quality and engineering evidence

| Item | Result |
|---|---|
| Ragas faithfulness | 0.9444 |
| Ragas answer relevancy | 0.9256 |
| Ragas context precision / recall | 1.0000 / 1.0000 |
| Ragas answer correctness | 0.8556 |
| Correct abstention (unanswerable/irrelevant) | 10/10 |
| Replica scaling | 18.8 -> 36.8 -> 69.4 req/s (1/2/4) |
| Fault tolerance | 6/6 checks passed |
| Online availability during ingestion | 6/6 queries HTTP 200 |
| Automated tests | 36 passed |

## Quick local run

```bash
cp .env.example .env          # set LLM_PROVIDER=groq and LLM_API_KEY
docker compose up --build -d
python scripts/seed_ingestion.py --path /data/sample
# open http://localhost:8080/
```

The live instance is already configured; the LLM key is intentionally **not**
included in the source bundle.

## Documentation

- [Teacher evaluation guide](docs/TEACHER_EVALUATION.md)
- [Technical report](docs/TECHNICAL_REPORT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [API](docs/API.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Live URLs](docs/LIVE_URLS.md)
- [Submission checklist](docs/SUBMISSION_CHECKLIST.md)
