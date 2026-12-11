module.exports = async function handler(_req, res) {
  const base = (process.env.BACKEND_URL || "").replace(/\/$/, "");
  if (!base) {
    res.status(500).json({ detail: "BACKEND_URL is not configured" });
    return;
  }
  try {
    const upstream = await fetch(`${base}/health`, {
      headers: { "bypass-tunnel-reminder": "true" },
    });
    const text = await upstream.text();
    res.status(upstream.status);
    res.setHeader("Content-Type", upstream.headers.get("content-type") || "application/json");
    res.send(text);
  } catch (error) {
    res.status(502).json({ detail: `RAG backend unreachable: ${error.name}` });
  }
};
