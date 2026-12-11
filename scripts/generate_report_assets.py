"""Generate architecture, evaluation and load-test figures for the report."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)
RESULTS = ROOT / "evaluation" / "results"
LOAD = ROOT / "load-testing" / "results"

INK = "#14213d"
MUTED = "#61708c"
ACCENT = "#1b6ef3"
OK = "#0f9d72"
WARN = "#b26a00"
BAD = "#c0392b"
GRID = "#dfe6f2"


def _style(ax, title: str, ylabel: str | None = None):
    ax.set_title(title, fontsize=13, fontweight="bold", color=INK, loc="left", pad=10)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.tick_params(colors=MUTED)
    if ylabel:
        ax.set_ylabel(ylabel, color=MUTED)


def ragas_chart() -> None:
    data = json.loads((RESULTS / "latest_groq_baseline.json").read_text(encoding="utf-8"))
    scores = data["ragas_metrics"]
    labels = ["Faithfulness", "Answer\nrelevancy", "Context\nprecision", "Context\nrecall", "Answer\ncorrectness"]
    keys = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]
    values = [scores.get(key, 0) for key in keys]
    fig, ax = plt.subplots(figsize=(9, 4.6), dpi=170)
    bars = ax.bar(labels, values, color=[ACCENT, "#4f8df7", OK, OK, "#7a5cf0"], width=0.62)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, value + 0.02, f"{value:.3f}", ha="center", va="bottom", fontsize=10, color=INK)
    ax.set_ylim(0, 1.08)
    _style(ax, "Real Groq LLM + Ragas - 50 questions", "score")
    fig.tight_layout()
    fig.savefig(ASSETS / "ragas_metrics.png", bbox_inches="tight")
    plt.close(fig)


def topk_chart() -> None:
    data = json.loads((RESULTS / "experiments_latest_live_mock.json").read_text(encoding="utf-8"))
    rows = data["rows"]
    labels = [row["label"].replace("_rerank0", "").replace("k", "top-k ") for row in rows]
    precision = [row["lexical_context_precision"] for row in rows]
    recall = [row["lexical_context_recall"] for row in rows]
    correctness = [row["lexical_answer_correctness"] for row in rows]
    x = range(len(rows))
    width = 0.25
    fig, ax = plt.subplots(figsize=(9, 4.6), dpi=170)
    ax.bar([i - width for i in x], precision, width, label="Precision", color=ACCENT)
    ax.bar(list(x), recall, width, label="Recall", color=OK)
    ax.bar([i + width for i in x], correctness, width, label="Correctness", color=WARN)
    ax.set_xticks(list(x), labels)
    ax.set_ylim(0, 1.05)
    ax.legend(frameon=False, loc="upper right")
    _style(ax, "Retrieval configuration comparison (mock LLM, live stack)", "score")
    fig.tight_layout()
    fig.savefig(ASSETS / "topk_comparison.png", bbox_inches="tight")
    plt.close(fig)


def load_replicas() -> None:
    rows = [json.loads((LOAD / f"replicas_{n}.json").read_text(encoding="utf-8")) for n in (1, 2, 4)]
    replicas = [row["replicas"] for row in rows]
    throughput = [row["throughput_rps"] for row in rows]
    avg = [row["avg_ms"] for row in rows]
    p95 = [row["p95_ms"] for row in rows]
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4.5), dpi=170)
    left.plot(replicas, throughput, marker="o", linewidth=2.5, color=ACCENT)
    left.set_xticks(replicas)
    left.set_xlabel("replicas (retrieval/generation/gateway/embedding)")
    _style(left, "Throughput vs replicas (mock LLM)", "requests / second")
    for x, y in zip(replicas, throughput):
        left.annotate(f"{y:.1f}", (x, y), textcoords="offset points", xytext=(0, 9), ha="center", fontsize=9, color=INK)
    right.plot(replicas, avg, marker="o", linewidth=2.5, label="average", color=WARN)
    right.plot(replicas, p95, marker="s", linewidth=2.5, label="P95", color=BAD)
    right.set_xticks(replicas)
    right.set_xlabel("replicas")
    right.legend(frameon=False)
    _style(right, "Latency vs replicas (25 users, 20 s)", "milliseconds")
    fig.tight_layout()
    fig.savefig(ASSETS / "load_replicas.png", bbox_inches="tight")
    plt.close(fig)


def load_scenarios() -> None:
    rows = [json.loads((LOAD / f"scenario_{u}.json").read_text(encoding="utf-8")) for u in (1, 10, 25, 50, 100)]
    users = [row["concurrency"] for row in rows]
    throughput = [row["throughput_rps"] for row in rows]
    avg = [row["avg_ms"] for row in rows]
    p95 = [row["p95_ms"] for row in rows]
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4.5), dpi=170)
    left.plot(users, throughput, marker="o", linewidth=2.5, color=ACCENT)
    left.set_xscale("log")
    left.set_xticks(users, [str(u) for u in users])
    left.set_xlabel("concurrent users")
    _style(left, "Throughput vs load (1 replica, mock LLM)", "requests / second")
    right.plot(users, avg, marker="o", linewidth=2.5, label="average", color=WARN)
    right.plot(users, p95, marker="s", linewidth=2.5, label="P95", color=BAD)
    right.set_xscale("log")
    right.set_xticks(users, [str(u) for u in users])
    right.set_xlabel("concurrent users")
    right.legend(frameon=False)
    _style(right, "Latency vs load (1 replica)", "milliseconds")
    fig.tight_layout()
    fig.savefig(ASSETS / "load_scenarios.png", bbox_inches="tight")
    plt.close(fig)


def resources_chart() -> None:
    rows = [json.loads((LOAD / f"replicas_{n}.json").read_text(encoding="utf-8")) for n in (1, 2, 4)]
    services = ["embedding", "gateway", "retrieval"]
    colors = [ACCENT, OK, WARN]
    x = range(len(rows))
    width = 0.24
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4.5), dpi=170)
    for index, (service, color) in enumerate(zip(services, colors)):
        cpu = [row["resources"].get(service, {}).get("cpu_percent") or 0 for row in rows]
        left.bar([i + (index - 1) * width for i in x], cpu, width, label=service, color=color)
        memory = [row["resources"].get(service, {}).get("memory_mb") or 0 for row in rows]
        right.bar([i + (index - 1) * width for i in x], memory, width, label=service, color=color)
    left.set_xticks(list(x), [f"{row['replicas']} replica" for row in rows])
    left.legend(frameon=False)
    _style(left, "Average CPU per replica (25 users)", "percent (100 = one core)")
    right.set_xticks(list(x), [f"{row['replicas']} replica" for row in rows])
    right.legend(frameon=False)
    _style(right, "Average memory per replica (25 users)", "MiB")
    fig.tight_layout()
    fig.savefig(ASSETS / "resources.png", bbox_inches="tight")
    plt.close(fig)


def box(ax, x, y, w, h, text, color, text_color="#ffffff"):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.012,rounding_size=0.03",
        linewidth=1.2, edgecolor=color, facecolor=color, alpha=0.95,
    )
    ax.add_patch(patch)
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=8.5, color=text_color, weight="bold")


def arrow(ax, x1, y1, x2, y2, color=MUTED):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=12, linewidth=1.4, color=color))


def architecture() -> None:
    fig, ax = plt.subplots(figsize=(15, 7.6), dpi=170)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.text(0.02, 0.96, "RAGOps - two pipelines, one vector store, full observability", fontsize=16, weight="bold", color=INK)

    ax.text(0.02, 0.86, "OFFLINE INGESTION", fontsize=10, weight="bold", color=MUTED)
    ax.text(0.56, 0.86, "ONLINE QUERY", fontsize=10, weight="bold", color=MUTED)

    offline = [
        (0.02, 0.72, "Policy PDFs /\nMarkdown", "#64748b"),
        (0.15, 0.72, "Ingestion API\nuploads / folder", "#2563eb"),
        (0.28, 0.72, "Redis queue\n+ job state", "#dc2626"),
        (0.41, 0.72, "N workers\nparse / dedup", "#7c3aed"),
        (0.41, 0.54, "Section-aware\nchunking", "#7c3aed"),
        (0.28, 0.54, "Embedding\n(bge-small)", "#0f9d72"),
        (0.15, 0.54, "Qdrant\nvectors + payload", "#0891b2"),
    ]
    for x, y, label, color in offline:
        box(ax, x, y, 0.115, 0.10, label, color)
    arrow(ax, 0.135, 0.77, 0.15, 0.77)
    arrow(ax, 0.265, 0.77, 0.28, 0.77)
    arrow(ax, 0.395, 0.77, 0.41, 0.77)
    arrow(ax, 0.467, 0.72, 0.467, 0.64)
    arrow(ax, 0.41, 0.59, 0.395, 0.59)
    arrow(ax, 0.28, 0.59, 0.265, 0.59)

    online = [
        (0.56, 0.72, "Chat UI\n(browser)", "#2563eb"),
        (0.69, 0.72, "Traefik\nedge LB", "#64748b"),
        (0.82, 0.72, "API gateway\nreplicas", "#2563eb"),
        (0.82, 0.54, "Retrieval\nreplicas", "#7c3aed"),
        (0.69, 0.54, "Embedding\nreplicas", "#0f9d72"),
        (0.56, 0.54, "Qdrant\nsearch", "#0891b2"),
        (0.43, 0.38, "Abstention gate\n+ answer cache", "#b26a00"),
        (0.56, 0.38, "Generation\nreplicas", "#7c3aed"),
        (0.69, 0.38, "LLM API\nGroq / fallback", "#dc2626"),
        (0.82, 0.38, "Answer +\ncitations", "#2563eb"),
    ]
    for x, y, label, color in online:
        box(ax, x, y, 0.115, 0.10, label, color)
    arrow(ax, 0.675, 0.77, 0.69, 0.77)
    arrow(ax, 0.805, 0.77, 0.82, 0.77)
    arrow(ax, 0.877, 0.72, 0.877, 0.64)
    arrow(ax, 0.675, 0.59, 0.69, 0.59)
    arrow(ax, 0.805, 0.59, 0.82, 0.59)
    arrow(ax, 0.82, 0.54, 0.545, 0.43)
    arrow(ax, 0.545, 0.43, 0.56, 0.43)
    arrow(ax, 0.675, 0.43, 0.69, 0.43)
    arrow(ax, 0.805, 0.43, 0.82, 0.43)

    # Shared vector store highlight
    ax.add_patch(FancyBboxPatch((0.13, 0.48), 0.12, 0.18, boxstyle="round,pad=0.01,rounding_size=0.02", linewidth=1.2, edgecolor="#0891b2", facecolor="none", linestyle="--"))
    ax.text(0.13, 0.45, "Shared Qdrant collection", fontsize=8, color="#0891b2")

    ax.text(0.02, 0.27, "OBSERVABILITY / OPS", fontsize=10, weight="bold", color=MUTED)
    obs = [
        (0.02, 0.12, "Prometheus\nmetrics + alerts", "#111827"),
        (0.15, 0.12, "Grafana\ndashboards", "#f59e0b"),
        (0.28, 0.12, "Loki +\nPromtail logs", "#2563eb"),
        (0.41, 0.12, "Alertmanager", "#dc2626"),
        (0.54, 0.12, "docker-exporter\nCPU / memory", "#0f9d72"),
        (0.67, 0.12, "36 tests\nCI", "#7c3aed"),
    ]
    for x, y, label, color in obs:
        box(ax, x, y, 0.115, 0.10, label, color)
    ax.text(0.80, 0.20, "Ingestion and query\nemit request IDs, stage\nlatencies and errors", fontsize=8.5, color=MUTED)

    fig.tight_layout()
    fig.savefig(ASSETS / "architecture.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    ragas_chart()
    topk_chart()
    load_replicas()
    load_scenarios()
    resources_chart()
    architecture()
    print("assets written to", ASSETS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
