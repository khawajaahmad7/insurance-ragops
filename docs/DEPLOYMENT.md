# Deployment and hosting

## 1. Current live deployment (AWS + Vercel)

The backend runs on **AWS EC2** (`ap-southeast-2`, free-tier `t3.micro`, Elastic
IP `52.65.229.212`) with Caddy automatic HTTPS via `sslip.io`; the chat UI is on
**Vercel**. See [LIVE_URLS.md](LIVE_URLS.md).

- Chat (Vercel): `https://insurance-ragops-chat.vercel.app/`
- Direct chat / API: `https://api.52.65.229.212.sslip.io/`
- API docs: `https://api.52.65.229.212.sslip.io/docs`
- Grafana: `https://grafana.52.65.229.212.sslip.io/d/ragops-overview`

No tunnel password is required. The VM runs the full Compose stack with the
free-tier lean profile (1 ingestion worker, 1 replica per online service, 4 GB
swap) and binds Qdrant/Prometheus/Loki/Traefik to localhost; only Caddy 80/443
is public.

The local Docker + LocalTunnel flow is kept only as a development fallback
(`scripts/start_tunnels.ps1`). The AWS path below is the production deployment.

## 1b. Permanent AWS/cloud backend + optional Vercel frontend

For a permanent public link, use:

- **Backend:** a 4 GB Ubuntu VM on AWS Lightsail/EC2 (or any cloud), running the
  Docker Compose stack behind Caddy with automatic HTTPS. See
  [deploy/cloud/README.md](../deploy/cloud/README.md), which includes the
  `docker-compose.prod.yml` override (UI/monitoring bound to localhost only).
- **Frontend (optional):** deploy `deploy/vercel` to Vercel with
  `BACKEND_URL=https://api.<your-host>`. See
  [deploy/vercel/README.md](../deploy/vercel/README.md). Vercel only serves the
  static chat UI + proxy; Qdrant/Redis/FastAPI must stay on the VM.

The current deployment already uses this pattern: AWS t3.micro in
ap-southeast-2 with Caddy TLS, and Vercel at
https://insurance-ragops-chat.vercel.app/.

## 2. Recommended persistent host: Linux VM

1. Provision Ubuntu 22.04+ with 4 vCPU / 8 GB RAM / 40 GB disk.
2. Install Docker Engine + Compose v2.
3. Clone the repository and configure secrets:

   ```bash
   cp .env.example .env
   # set LLM_PROVIDER / LLM_API_KEY / LLM_MODEL / RAGAS_* and a strong Grafana password
   chmod 600 .env
   ```

4. Deploy:

   ```bash
   docker compose up --build -d
   python scripts/seed_ingestion.py --path /data/sample --base-url http://localhost:8080
   ```

5. Put TLS in front. Two good options:

   **Caddy reverse proxy** (ports 80/443):

   ```caddyfile
   api.example.com {
       reverse_proxy 127.0.0.1:8080
   }
   grafana.example.com {
       reverse_proxy 127.0.0.1:3000
   }
   ```

   **Cloudflare named tunnel** (no inbound ports):

   ```bash
   cloudflared tunnel login
   cloudflared tunnel create ragops
   cloudflared tunnel route dns ragops api.example.com
   cloudflared tunnel route dns ragops grafana.example.com
   # config.yml ingress:
   #   - hostname: api.example.com
   #     service: http://localhost:8080
   #   - hostname: grafana.example.com
   #     service: http://localhost:3000
   #   - service: http_status:404
   cloudflared tunnel run ragops
   ```

6. Keep Compose alive across reboots:

   ```bash
   sudo tee /etc/systemd/system/ragops.service >/dev/null <<'EOF'
   [Unit]
   Description=RAGOps Compose stack
   Requires=docker.service
   After=docker.service
   [Service]
   WorkingDirectory=/opt/ragops
   ExecStart=/usr/bin/docker compose up -d
   ExecStop=/usr/bin/docker compose down
   Restart=always
   [Install]
   WantedBy=multi-user.target
   EOF
   sudo systemctl enable --now ragops
   ```

7. Back up the `qdrant_data` and `redis_data` volumes regularly.

## 3. Security checklist for public hosting

- Keep `.env` out of git; use Docker secrets or a vault in production.
- Change `GF_SECURITY_ADMIN_PASSWORD`; optionally disable anonymous Grafana
  access (`GF_AUTH_ANONYMOUS_ENABLED=false`) and share a login instead.
- Put authentication/rate limiting in front of the public API if it is not a
  course demo (Traefik middleware, API gateway, or Cloudflare Access).
- Do not expose Prometheus, Loki, Alertmanager, Qdrant or the Docker socket.
- Restrict `INGEST_ALLOWED_ROOTS` and upload size.
- Rotate the LLM key and restart the generation service.

## 4. LLM rate limits on the free Groq tier

Observed during evaluation:

- `qwen/qwen3.8-27b` hit the **200,000 tokens/day** free-tier cap during Ragas.
- `openai/gpt-oss-120b` also returned 429s under concurrent evaluation traffic.
- The hosted demo therefore sets `LLM_MAX_RPM=6`, a fallback model
  (`allam-2-7b`), and a 24 h answer cache. The eight sample questions are
  pre-warmed; repeated demo queries are served from Redis in ~45 ms.
- For production, use a paid tier, a locally hosted model, or a second provider.

## 5. Updating the deployment

```bash
git pull
docker compose up --build -d
python scripts/seed_ingestion.py --path /data/sample   # only when the corpus changes
```

Verify:

```bash
curl -s http://localhost:8080/ready
python scripts/verify_observability.py
python scripts/fault_tolerance.py
```
