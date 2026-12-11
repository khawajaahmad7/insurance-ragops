# Deployment and hosting

## 1. Current live demo (quick tunnels)

The stack runs under Docker Desktop on a Windows host and is exposed through
two ephemeral LocalTunnel URLs (see [LIVE_URLS.md](LIVE_URLS.md)):

- API → `http://localhost:8080` (Traefik)
- Grafana → `http://localhost:3000` (anonymous Viewer, admin in `.env`)

Restart/refresh the tunnels:

```powershell
.\scripts\start_tunnels.ps1     # prints new URLs + tunnel password
.\scripts\stop_tunnels.ps1
```

The host must stay powered on and connected. Quick tunnels have no uptime
guarantee and URLs change after a restart.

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

This requires cloud/Vercel account access; the current LocalTunnel URLs remain a
working interim demo.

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
