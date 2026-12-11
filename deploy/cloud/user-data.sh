#!/usr/bin/env bash
# Optional cloud-init / EC2 user-data bootstrap for an Ubuntu 22.04+ host.
# It installs Docker, the Compose plugin and Caddy. It does NOT include secrets.
set -euo pipefail

# Add swap for the 1 GB free-tier instance (the full stack needs headroom).
if [ ! -f /swapfile ]; then
  fallocate -l 4G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=4096
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10
fi

apt-get update
apt-get install -y ca-certificates curl git caddy
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
systemctl enable --now caddy

# Create a non-root deploy directory.
mkdir -p /opt/ragops
chown ubuntu:ubuntu /opt/ragops 2>/dev/null || true
cat > /opt/ragops/README_FIRST.txt <<'EOF'
Clone the repository here, copy .env.example to .env and fill the LLM key,
then run:
  docker compose -f docker-compose.yml -f deploy/cloud/docker-compose.prod.yml up -d --build
  python scripts/seed_ingestion.py --path /data/sample
Edit /etc/caddy/Caddyfile from deploy/cloud/Caddyfile and run:
  systemctl reload caddy
EOF
echo "Bootstrap complete"
