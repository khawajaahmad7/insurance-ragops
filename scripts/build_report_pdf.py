"""Render docs/TECHNICAL_REPORT.md to technical-report.pdf via Edge headless."""

from __future__ import annotations

import subprocess
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SOURCE = DOCS / "TECHNICAL_REPORT.md"
HTML = DOCS / "report.html"
PDF = ROOT / "technical-report.pdf"

CSS = """
@page { size: A4; margin: 16mm 14mm 18mm 14mm; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body {
  font-family: "Segoe UI", Arial, sans-serif; color: #14213d; font-size: 10.2pt;
  line-height: 1.55; margin: 0;
}
.cover {
  page-break-after: always; min-height: 250mm; display: flex; flex-direction: column;
  justify-content: center; padding: 24mm 10mm;
  background: linear-gradient(135deg, #eef4ff 0%, #ffffff 65%);
  border-left: 10px solid #1b6ef3;
}
.cover .kicker { color: #1b6ef3; font-weight: 700; letter-spacing: 0.12em; font-size: 10pt; }
.cover h1 { font-size: 30pt; line-height: 1.12; margin: 10mm 0 5mm; color: #14213d; }
.cover p { color: #61708c; font-size: 11.5pt; max-width: 150mm; }
.cover .meta { margin-top: 18mm; color: #14213d; font-size: 11pt; line-height: 2; }
h1 { font-size: 18pt; border-bottom: 2px solid #1b6ef3; padding-bottom: 2mm; page-break-before: always; }
h1:first-of-type { page-break-before: auto; }
h2 { font-size: 14pt; margin-top: 8mm; color: #14213d; }
h3 { font-size: 11.5pt; margin-top: 6mm; color: #1b6ef3; }
p { margin: 2.2mm 0; }
ul, ol { margin: 2mm 0 3mm 5mm; padding-left: 4mm; }
code { background: #f1f5fb; border-radius: 2px; padding: 0 1mm; font-size: 9pt; }
pre { background: #0f172a; color: #e2e8f0; padding: 3mm; border-radius: 2mm; overflow-x: auto; font-size: 8.2pt; white-space: pre-wrap; page-break-inside: avoid; }
pre code { background: transparent; color: inherit; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 3mm 0 4mm; font-size: 9pt; page-break-inside: avoid; }
th, td { border: 1px solid #dfe6f2; padding: 1.4mm 2mm; vertical-align: top; }
th { background: #eef4ff; text-align: left; }
tr:nth-child(even) td { background: #fafcff; }
img { max-width: 100%; max-height: 175mm; object-fit: contain; display: block; margin: 4mm auto 1.5mm; page-break-inside: avoid; }
em { color: #61708c; }
blockquote { border-left: 3px solid #b26a00; background: #fff8ec; padding: 2mm 4mm; margin: 3mm 0; color: #5b4a2a; }
a { color: #1b6ef3; text-decoration: none; }
"""

COVER = """
<div class="cover">
  <div class="kicker">MACHINE LEARNING OPERATIONS - ASSIGNMENT 03</div>
  <h1>RAGOps: A Scalable Insurance RAG System with Production MLOps</h1>
  <p>Offline ingestion and online query pipelines, Qdrant, open-source embeddings,
  a hosted LLM, Docker Compose scaling, Prometheus/Grafana/Loki observability,
  Ragas evaluation, load testing and fault-tolerance experiments.</p>
  <div class="meta">
    <div><strong>Student:</strong> ______________________________</div>
    <div><strong>Roll number:</strong> ____________________________</div>
    <div><strong>Course:</strong> Machine Learning Operations</div>
    <div><strong>Date:</strong> December 2026</div>
  </div>
</div>
"""


def build_html() -> None:
    body = markdown.markdown(
        SOURCE.read_text(encoding="utf-8"),
        extensions=["tables", "fenced_code", "sane_lists", "toc"],
    )
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>RAGOps Technical Report</title>
<style>{CSS}</style></head><body>{COVER}{body}</body></html>"""
    HTML.write_text(html, encoding="utf-8")


def main() -> int:
    build_html()
    edge_candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ]
    browser = next((path for path in edge_candidates if path.exists()), None)
    if browser is None:
        raise SystemExit("No Chromium browser found for PDF rendering")
    if PDF.exists():
        PDF.unlink()
    url = HTML.resolve().as_uri()
    profile_dir = Path(r"C:\Users\ahmad\AppData\Local\Temp\opencode") / "edge-report-profile"
    command = [
        str(browser),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--user-data-dir=" + str(profile_dir),
        "--no-pdf-header-footer",
        "--virtual-time-budget=15000",
        f"--print-to-pdf={PDF}",
        url,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    print(result.stdout[-1000:])
    print(result.stderr[-1000:])
    if not PDF.exists():
        raise SystemExit("PDF was not created")
    print(f"PDF written: {PDF} ({PDF.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
