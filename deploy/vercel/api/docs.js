module.exports = function handler(_req, res) {
  const base = (process.env.BACKEND_URL || "").replace(/\/$/, "");
  if (!base) {
    res.status(500).json({ detail: "BACKEND_URL is not configured" });
    return;
  }
  res.redirect(302, `${base}/docs`);
};
