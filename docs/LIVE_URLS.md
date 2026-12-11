# Live demo URLs

Deployed on **AWS EC2** (`ap-southeast-2`, free-tier `t3.micro`, Elastic IP
`52.65.229.212`) with **Caddy** automatic HTTPS via `sslip.io`, and a **Vercel**
frontend. The full Docker Compose stack (Qdrant, Redis, embedding, retrieval,
generation, gateway, ingestion, Prometheus, Grafana, Loki, Alertmanager,
docker-exporter) runs on the VM.

| Resource | URL |
|----------|-----|
| **Chat (Vercel)** | **https://insurance-ragops-chat.vercel.app/** |
| Direct chat on AWS | https://api.52.65.229.212.sslip.io/ |
| API query endpoint | https://api.52.65.229.212.sslip.io/query |
| Swagger / OpenAPI | https://api.52.65.229.212.sslip.io/docs |
| Readiness | https://api.52.65.229.212.sslip.io/ready |
| Grafana dashboard (anonymous Viewer) | https://grafana.52.65.229.212.sslip.io/d/ragops-overview |
| Grafana home | https://grafana.52.65.229.212.sslip.io |
| GitHub repository | https://github.com/khawajaahmad7/insurance-ragops |

No LocalTunnel password is required: the AWS API and Grafana use automatic
Let's Encrypt certificates. The Vercel serverless proxy forwards `/query`,
`/ready`, `/health` and `/docs` to the AWS backend.

## Deployment facts

- Region: `ap-southeast-2` (Sydney), instance `t3.micro`, 20 GB disk, 4 GB swap.
- Free-tier lean profile: one ingestion worker and one replica of each online
  service.
- Qdrant/Prometheus/Loki/Alertmanager/Traefik bind to `127.0.0.1` on the VM;
  only Caddy ports 80/443 (and restricted SSH 22) are public.
- Security group: 22 from the deploy host, 80/443 from the internet.
- The Elastic IP is stable; the Vercel `BACKEND_URL` points at
  `https://api.52.65.229.212.sslip.io`.
- Eight sample questions and two abstention probes are pre-warmed in the AWS
  Redis cache, so they return immediately. Uncached questions can take up to
  ~10 s because of the free Groq tier's 6 requests/minute throttle.
- Vercel Hobby serverless functions have a short timeout; use the **direct AWS
  chat** (`https://api.52.65.229.212.sslip.io/`) for arbitrary uncached
  questions. The Vercel page is ideal for the pre-warmed walkthrough.
- If the VM is rebooted, the containers restart automatically and Caddy renews
  certificates. If the Elastic IP changes, update Vercel `BACKEND_URL` and
  redeploy (see `deploy/vercel/README.md`).

## Quick checks

```bash
curl -s https://api.52.65.229.212.sslip.io/ready
curl -s -X POST https://api.52.65.229.212.sslip.io/query \
  -H "Content-Type: application/json" \
  -d '{"question":"What risks are covered under the motor insurance policy?"}'
```
