# Repository structure

The project keeps its Python services under a single `services/` package root so
they can share `common/` (configuration, JSON logging, Prometheus metrics, the
DNS load-balancing HTTP client, Qdrant wrapper, chunking, IDs and schemas). The
assignment's suggested service names map as follows:

| Suggested directory | Actual location | Purpose |
|---------------------|-----------------|---------|
| `ingestion/` | `services/ingestion/` | PDF/Markdown parsing, chunking, dedup/versioned indexing, API and async workers |
| `embedding-service/` | `services/embedding/` | bge-small REST embedding service with Redis cache |
| `retrieval-service/` | `services/retrieval/` | Query embedding, Qdrant search, optional cross-encoder rerank |
| `generation-service/` | `services/generation/` | Prompt construction, LLM providers/fallback, citations, abstention |
| `api-gateway/` | `services/gateway/` | Public `/query` orchestration, answer cache, abstention gate |
| `chat-ui/` | `services/chat-ui/` | Static browser chat interface served by nginx |
| shared | `services/common/` | Common library imported by every service |
| `evaluation/` | `evaluation/` | 50-question dataset, Ragas/lexical evaluation, results |
| `load-testing/` | `load-testing/` | Locust file, replica/scenario benchmark and results |
| `monitoring/` | `monitoring/` | Prometheus, Grafana, Loki, Promtail, Alertmanager, docker-exporter |
| `qdrant/` | `qdrant/` + Compose `qdrant` service | Qdrant server and optional sharding/replication cluster demo |
| `tests/` | `tests/` | 42 unit/integration tests |
| `docs/` | `docs/` | Architecture, API, dataset, report, operations, deployment |
| cloud deployment | `deploy/cloud/` | AWS/Linux VM Compose override, Caddy TLS, bootstrap |
| Vercel frontend | `deploy/vercel/` | Static chat UI + serverless proxy to the backend |
| root | `docker-compose.yml`, `.env.example`, `README.md`, `requirements.txt`, `technical-report.pdf` | Deployment and submission artifacts |

The `qdrant/` directory contains the cluster demonstration; the main Compose
stack runs one persistent Qdrant node with the `qdrant_data` volume.

The `chat-ui` and `docker-exporter` are additional operational services beyond
the suggested structure (browser interface and per-service CPU/memory metrics).
