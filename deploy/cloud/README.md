# Permanent cloud deployment (AWS or any Linux VM)

The RAG backend is a **stateful multi-container stack** (Qdrant, Redis, FastAPI,
workers, monitoring), so it needs a persistent Docker host. Vercel is only used
for the optional chat frontend. This kit runs the backend on one Ubuntu VM,
exposes only 80/443 through Caddy (TLS), and keeps every other port bound to
localhost.

## Recommended sizes and cost

| Provider | Instance | Notes |
|----------|----------|-------|
| AWS Lightsail | Ubuntu 22.04, 4 GB RAM, 2 vCPU, 80 GB SSD | Simplest AWS option; fixed monthly price (~$12-20). Static IP + firewall. |
| AWS EC2 | `t3.medium` (4 GB), 30+ GB gp3, Elastic IP | Security group: 22, 80, 443 only. |
| Azure/GCP/DigitalOcean/Hetzner | 4 GB RAM VM | Same Docker steps. |

The embedding service needs ~0.4 GB RAM, Qdrant ~0.3 GB, the other services
~50-100 MB each. 4 GB is comfortable; 2 GB needs swap and may be tight.

## 0. One-command AWS provisioning (optional)

If AWS CLI is configured with an IAM user that has `AmazonEC2FullAccess`:

```powershell
.\deploy\cloud\aws_provision.ps1 -Region ap-southeast-2 -InstanceType t3.micro
```

It resolves the default VPC/Ubuntu AMI, creates a key pair under
`deploy/cloud/keys/`, a security group (22 from your current IP, 80/443 public),
launches the instance with 4 GB swap + Docker + Caddy user data, allocates an
Elastic IP, and writes `deploy/cloud/aws_instance.json`.

Without EC2 permissions, create the VM in the console using the steps below.

## 1. Create the VM and network

**Lightsail:** create an Ubuntu 22.04 instance, attach a static IP, and add
firewall rules for SSH (22), HTTP (80), HTTPS (443). Do not open 8080/3000/9090.

**EC2:** launch Ubuntu 22.04, `t3.medium`, 30+ GB gp3, create/select a key pair,
allocate an Elastic IP and associate it. Security group inbound: 22, 80, 443.

Optionally paste `deploy/cloud/user-data.sh` as EC2 user data; it installs
Docker, the Compose plugin and Caddy.

## 2. Install Docker and Caddy

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git caddy
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER   # log out/in once
```

## 3. Clone and configure

```bash
git clone https://github.com/khawajaahmad7/insurance-ragops.git
cd insurance-ragops
cp .env.example .env
chmod 600 .env
nano .env
```

Set at least:

```dotenv
LLM_PROVIDER=groq
LLM_API_KEY=<your Groq key>
LLM_MODEL=openai/gpt-oss-120b
RAGAS_LLM_PROVIDER=groq
RAGAS_LLM_MODEL=openai/gpt-oss-120b
RAGAS_LLM_API_KEY=<same key>
LLM_MAX_RPM=6
LLM_FALLBACK_MODELS=allam-2-7b
ANSWER_CACHE_TTL_S=86400
GF_SECURITY_ADMIN_PASSWORD=<strong password>
# Grafana is anonymous Viewer by default; set GF_AUTH_ANONYMOUS_ENABLED=false
# in docker-compose.yml if you want a login wall.
```

Use the **prod override** so Qdrant, Prometheus, Grafana, Traefik and Loki are
bound to `127.0.0.1` only:

```bash
docker compose -f docker-compose.yml -f deploy/cloud/docker-compose.prod.yml up -d --build
```

On a free-tier `t3.micro`/`t2.micro` (1 GB), also add the lean override and
4 GB swap (`user-data.sh` creates it):

```bash
docker compose -f docker-compose.yml \
  -f deploy/cloud/docker-compose.prod.yml \
  -f deploy/cloud/docker-compose.free-tier.yml up -d --build
```

A 2 GB `t3.small` / Lightsail plan is more comfortable; use the prod override
without the free-tier file.

Seed the sample corpus:

```bash
curl -s -X POST http://localhost:8080/ingest/folder \
  -H "Content-Type: application/json" \
  -d '{"path":"/data/sample","force":false,"recursive":true}'
sleep 5
curl -s http://localhost:8080/stats
```

## 4. TLS and domains with Caddy

Use a real domain or a free `sslip.io` hostname (for a static IP `203.0.113.10`,
use `api.203.0.113.10.sslip.io` and `grafana.203.0.113.10.sslip.io`).

```bash
sudo cp deploy/cloud/Caddyfile /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile     # replace api.example.com / grafana.example.com
sudo systemctl reload caddy
```

Caddy obtains and renews Let's Encrypt certificates automatically. Test:

```bash
curl -s https://api.<host-or-ip>.sslip.io/ready
curl -s https://api.<host-or-ip>.sslip.io/stats
```

The backend already serves the chat UI at `https://api.../` and Swagger at
`https://api.../docs`; Grafana is at `https://grafana.../`.

## 5. Optional Vercel chat frontend

Vercel gives a stable `*.vercel.app` link and proxies the browser requests to the
backend (see `deploy/vercel/README.md`):

1. Vercel -> New Project -> import `khawajaahmad7/insurance-ragops`.
2. Root Directory: `deploy/vercel`.
3. Environment variable: `BACKEND_URL=https://api.<host>`.
4. Deploy.

The Vercel page calls `/query` on its own domain; the serverless proxy forwards
to the HTTPS backend. Cached sample questions are fast; uncached requests may be
limited by the Vercel Hobby function timeout.

If you do not need a Vercel link, use the backend root chat UI directly.

## 6. Operations

```bash
# update after a git push
git pull
docker compose -f docker-compose.yml -f deploy/cloud/docker-compose.prod.yml up -d --build

# health
curl -s https://api.<host>/ready
python3 scripts/verify_observability.py   # local URLs if run on the VM

# logs
docker compose logs -f gateway generation retrieval
```

Back up the `qdrant_data` and `redis_data` Docker volumes. Rotate the Groq key
periodically and restart generation after changing `.env`.

## Security checklist

- Cloud firewall/Security Group: only 22/80/443 inbound.
- Prod override binds Qdrant/Prometheus/Grafana/Loki/Traefik to localhost.
- Grafana anonymous Viewer is convenient for grading; disable it for private use.
- The public API is unauthenticated by design for the course demo; add
  authentication (Caddy/Cloudflare Access/Traefik middleware) for real traffic.
- Never commit `.env`; use the VM's file permissions or a secrets manager.
- Keep the LLM free-tier limits in mind; use `LLM_MAX_RPM`, fallback model and
  the 24 h answer cache, or upgrade the provider.
