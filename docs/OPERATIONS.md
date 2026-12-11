# Operations runbook

## Daily checks

```bash
docker compose ps
curl -s http://localhost:8080/health
curl -s http://localhost:8080/ready
curl -s http://localhost:8080/stats
```

After recreating the gateway (or scaling it), Traefik may need a few seconds to
discover the new container. Poll `/ready` before sending traffic; a transient
Traefik `404` during this window is expected.

Loki's `/ready` endpoint can return `503` in single-binary mode even while it is
serving queries. Confirm it through Grafana's Loki datasource or
`http://localhost:3100/loki/api/v1/status/buildinfo` (HTTP 200).

| Check | Expected |
|-------|----------|
| `gateway/health` | `200 {"status":"ok"}` |
| `gateway/ready` | `200` with `retrieval=true`, `generation=true` |
| `gateway/stats` | positive vector count after seed |
| Grafana → RAGOps dashboard | throughput > 0, no red error panels |
| Prometheus → Alerts | no firing critical alerts |

## Start / stop / rebuild

```bash
docker compose up --build -d          # deploy
docker compose down                   # stop (keeps volumes)
docker compose down -v                # stop and delete all data (destructive)
docker compose logs -f gateway        # tail JSON logs
docker compose restart retrieval      # restart a tier
docker compose ps --format json       # inspect replica health
```

## Scaling

```bash
docker compose up -d --scale retrieval=4 --scale generation=4 --scale gateway=4
docker compose up -d --scale ingestion-worker=8
docker compose up -d --scale retrieval=1 --scale generation=1 --scale gateway=1  # rollback
```

Traefik automatically balances gateway replicas; the gateway resolves all
retrieval/generation/embedding replica IPs and round-robins. Prometheus
`dns_sd_configs` starts scraping new replicas automatically. Watch
`ragops_http_requests_total` per instance to confirm traffic distribution.

## Alert runbook

| Alert | First checks | Action |
|-------|--------------|--------|
| `ServiceDown` | `docker compose ps`, `docker compose logs <svc>` | restart the tier, check OOM (`docker stats`), check dependencies |
| `HighErrorRate` | Grafana error panel, Loki `{service=...} \| json \| level="error"` | inspect 5xx reason; roll back a bad deploy; check Qdrant/LLM availability |
| `HighLatencyP95` | stage latency panel | scale the bottleneck tier; check LLM provider status; reduce `DEFAULT_TOP_K`/rerank |
| `LLMProviderFailures` | generation logs, provider status page | verify key/quota; wait out 429s; switch `LLM_PROVIDER` or raise replicas |
| `HighAbstentionRate` | `ragops_abstentions_total` by reason; retrieval top score | re-index missing docs; lower `ABSTAIN_MIN_SCORE` only after quality review |
| `IngestionFailures` | `/jobs/<id>`, worker logs | fix bad PDFs; confirm embedding service is up; retry the job |
| `QdrantCollectionEmpty` | `/stats`, ingestion job status | seed data; check embedding/Qdrant connectivity |

## Ingestion troubleshooting

```bash
curl -s http://localhost:8080/queue
curl -s http://localhost:8080/jobs?limit=5
curl -s http://localhost:8080/jobs/<job_id>
docker compose logs -f ingestion-worker
```

- Job stuck in `queued`: no worker consuming; check `ingestion-worker` health and
  Redis (`docker compose exec redis redis-cli llen ragops:ingest:queue`).
- All documents `failed` with embedding errors: embedding service not ready
  (`/ready`), or model download failed (check logs; set
  `EMBEDDING_ALLOW_FALLBACK=true` for offline demos).
- `duplicate_sha256`: expected de-duplication; use `/reindex` only if a forced
  refresh is required.
- `path outside allowed roots`: add the root to `INGEST_ALLOWED_ROOTS`.

## Log queries (Grafana Explore → Loki)

```logql
{service="gateway"} | json | level="error"
{service="generation"} | json | event="llm_call_failed"
{service="ingestion-worker"} | json | event="document_indexed"
{service=~"retrieval|generation"} | json | request_id="<id>"
sum by (service) (rate({service=~".+"} | json [5m]))
```

## Qdrant backup / restore

```bash
# snapshot
docker compose exec qdrant bash -c \
  "curl -s -X POST http://localhost:6333/collections/insurance_policies/snapshots"
# list / download snapshots from the Qdrant UI (http://localhost:6333/dashboard)
# restore (example)
docker compose exec qdrant bash -c \
  "curl -s -X PUT 'http://localhost:6333/collections/insurance_policies/snapshots/recover' \
   -H 'Content-Type: application/json' -d '{\"location\":\"file:///qdrant/snapshots/...\"}'"
```

Alternatively back up the `qdrant_data` volume with your infrastructure tooling.

## Data reset (demo)

```bash
docker compose down
docker volume rm ragops_qdrant_data ragops_redis_data
docker compose up -d
python scripts/seed_ingestion.py --path /data/sample
```

> Volume names are prefixed with the Compose project name (`ragops_` by default).

## Current AWS deployment

The live backend is an AWS EC2 `t3.micro` in `ap-southeast-2` with a stable
Elastic IP and Caddy automatic HTTPS. Vercel hosts the chat frontend.

- API/chat: `https://api.52.65.229.212.sslip.io/`
- Grafana: `https://grafana.52.65.229.212.sslip.io/d/ragops-overview`

Operate it over SSH:

```bash
ssh -i deploy/cloud/keys/ragops-aws-key.pem ubuntu@52.65.229.212
cd ~/insurance-ragops
sudo docker compose -f docker-compose.yml \
  -f deploy/cloud/docker-compose.prod.yml \
  -f deploy/cloud/docker-compose.free-tier.yml ps
```

The containers use `restart: unless-stopped`, Docker and Caddy are enabled at
boot, and the Elastic IP is stable, so the deployment survives reboots. The
local Docker + LocalTunnel scripts are a development fallback only. The full
cloud recipe is in [DEPLOYMENT.md](DEPLOYMENT.md) and
[deploy/cloud/README.md](../deploy/cloud/README.md).

## Groq free-tier limits

If generation returns 503 under load, check `docker compose logs generation` for
HTTP 429. The free tier limits tokens/day and requests/minute. The hosted stack
uses `LLM_MAX_RPM=6`, a fallback model, and a 24 h answer cache. For production,
use a paid tier, add another provider, or self-host a model.

## Security maintenance

- Rotate `LLM_API_KEY` and update `.env`, then `docker compose up -d` to recreate
  affected services.
- Change `GF_SECURITY_ADMIN_PASSWORD` before exposing Grafana.
- Restrict `INGEST_ALLOWED_ROOTS` and `MAX_UPLOAD_MB`.
- Put TLS and authentication in front of the edge (Traefik or an external proxy).
