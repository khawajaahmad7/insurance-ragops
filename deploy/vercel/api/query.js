// Vercel serverless proxy for POST /query.
// The Vercel project only serves the static chat UI; the RAG backend runs on a
// persistent Docker host (AWS/VM). Set BACKEND_URL in Vercel project env vars.

module.exports = async function handler(req, res) {
  if (req.method !== "POST") {
    res.status(405).json({ detail: "POST only" });
    return;
  }
  const base = (process.env.BACKEND_URL || "").replace(/\/$/, "");
  if (!base) {
    res.status(500).json({ detail: "BACKEND_URL is not configured" });
    return;
  }
  try {
    const upstream = await fetch(`${base}/query`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        // Harmless for AWS; lets the current quick tunnel bypass its reminder page.
        "bypass-tunnel-reminder": "true",
      },
      body: JSON.stringify(req.body || {}),
    });
    const text = await upstream.text();
    res.status(upstream.status);
    res.setHeader("Content-Type", upstream.headers.get("content-type") || "application/json");
    res.send(text);
  } catch (error) {
    res.status(502).json({ detail: `RAG backend unreachable: ${error.name}` });
  }
};
