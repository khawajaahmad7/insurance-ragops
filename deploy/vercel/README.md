# Vercel frontend

**Current deployment:** <https://insurance-ragops-chat.vercel.app/>

Vercel hosts **only the chat UI** and a thin serverless proxy. It cannot run
Qdrant, Redis, the FastAPI services, background ingestion workers or the
monitoring stack. Run the RAG backend on a persistent Docker host (AWS/VM), then
point Vercel at it.

The deployed project currently points `BACKEND_URL` at the AWS backend:
`https://api.52.65.229.212.sslip.io`. To change the backend (for example after
creating a new Elastic IP), update the project env and redeploy from the repo
root (the project Root Directory is already set to `deploy/vercel`):

```powershell
npx vercel env add BACKEND_URL production --value https://new-backend-url --force
npx vercel deploy --prod --yes
```

## Why a proxy?

The chat UI calls same-origin `/query`, `/ready`, `/health` and `/docs`.
`vercel.json` rewrites those paths to `api/*.js` serverless functions, which
forward the request to `BACKEND_URL`. This avoids browser CORS and hides the
backend URL from the HTML.

## Deploy with the Vercel dashboard (easiest)

1. Push this repository to GitHub (already done).
2. In Vercel: **Add New -> Project -> Import** the `insurance-ragops` repo.
3. Set **Root Directory** to `deploy/vercel`.
4. Framework preset: **Other**. No build command is required.
5. Add environment variable:
   - `BACKEND_URL` = `https://api.52.65.229.212.sslip.io` (current AWS backend)
6. Deploy.

## Deploy with the CLI

```bash
cd deploy/vercel
vercel login
vercel env add BACKEND_URL production
# paste the HTTPS backend URL when prompted
vercel --prod
```

`vercel whoami` must be authenticated. The CLI cannot deploy while logged out.

## Important limits

- Vercel Hobby functions have a short execution limit. Cached/pre-warmed
  questions are sub-second; an uncached RAG request may hit the limit. Use a Pro
  plan or an AWS backend with a longer function timeout for uncached queries.
- The backend **must be HTTPS** for a browser page served by Vercel (mixed
  content is blocked). The current AWS deployment uses Caddy + Let's Encrypt;
  no LocalTunnel is involved.
- The Vercel project is only the frontend; scaling/observability remain on the
  backend host.
