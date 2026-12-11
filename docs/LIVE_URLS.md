# Live demo URLs

Generated: 2026-12-11 (local Windows host → LocalTunnel → Docker Compose).

| Resource | URL |
|----------|-----|
| **Vercel chat (stable frontend)** | **https://insurance-ragops-chat.vercel.app/** |
| Vercel backend target | current LocalTunnel URL set as `BACKEND_URL`; update + redeploy after a tunnel restart |
| Direct chat (current backend tunnel) | https://heavy-mirrors-sleep.loca.lt/ |
| API query endpoint | https://heavy-mirrors-sleep.loca.lt/query |
| Swagger / OpenAPI | https://heavy-mirrors-sleep.loca.lt/docs |
| Readiness | https://heavy-mirrors-sleep.loca.lt/ready |
| Grafana dashboard (anonymous viewer) | https://chatty-carrots-run.loca.lt/d/ragops-overview |
| Grafana home | https://chatty-carrots-run.loca.lt |

LocalTunnel may show a password page in a browser. The tunnel password is the
host's public IP (fetch it with `https://loca.lt/mytunnelpassword`); at the time
of publishing it was `39.37.143.177`. API clients can send
`bypass-tunnel-reminder: true` to skip the interstitial.

- Grafana admin credentials live only in the host `.env` (`GF_SECURITY_ADMIN_*`);
  dashboard viewing does not require a login (anonymous Viewer role).
- These are **ephemeral quick tunnels** tied to this machine. They change if the
  machine or tunnel processes restart. Re-run `scripts/start_tunnels.ps1`.
- For a permanent URL, follow [DEPLOYMENT.md](DEPLOYMENT.md) (VPS or a named
  Cloudflare tunnel).

**GitHub repository:** <https://github.com/khawajaahmad7/insurance-ragops>

## Quick API check

```bash
curl -s https://heavy-mirrors-sleep.loca.lt/ready
curl -s -X POST https://heavy-mirrors-sleep.loca.lt/query \
  -H "Content-Type: application/json" \
  -d '{"question":"What risks are covered under the motor insurance policy?"}'
```
