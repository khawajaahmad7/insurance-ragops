"""Run the query-time experiment matrix (top-k and reranking).

Chunk-size and overlap experiments require re-indexing with different
`CHUNK_SIZE` / `CHUNK_OVERLAP` values.  Use `scripts/run_chunk_experiments.ps1`
(or the documented commands in docs/TECHNICAL_REPORT.md) and point this script
at each configuration, or run `run_ragas.py` after every re-index.

Example:
    python run_experiments.py --top-k 3,5,10 --rerank both --tag matrix
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import os
from pathlib import Path
from statistics import mean

from eval_common import (
    category_latency,
    collect,
    latency_stats,
    lexical_metrics,
    load_dataset,
    save_json,
)
from run_ragas import METRIC_NAMES, run_ragas_metrics

DEFAULT_DATASET = Path(__file__).resolve().parent / "dataset" / "qa.jsonl"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results"


def _parse_top_k(raw: str) -> list[int]:
    values = [int(part) for part in raw.split(",") if part.strip()]
    return values or [5]


def _parse_rerank(raw: str) -> list[bool | None]:
    value = raw.lower()
    if value == "both":
        return [False, True]
    if value in ("on", "true", "1"):
        return [True]
    if value in ("off", "false", "0"):
        return [False]
    return [None]


async def run(args: argparse.Namespace) -> int:
    items = load_dataset(args.dataset)
    if args.limit:
        items = items[: args.limit]
    configs = [
        {"top_k": top_k, "rerank": rerank}
        for top_k in _parse_top_k(args.top_k)
        for rerank in _parse_rerank(args.rerank)
    ]

    rows = []
    details = []
    for config in configs:
        label = f"k{config['top_k']}_rerank{int(bool(config['rerank']))}"
        print(f"Running configuration {label} over {len(items)} questions...")
        results = await collect(
            args.base_url,
            items,
            top_k=config["top_k"],
            rerank=config["rerank"],
            concurrency=args.concurrency,
        )
        answered = [
            r for r in results if r.get("answerable", True) and not r.get("abstained") and not r.get("error")
        ]
        by_id = {item["id"]: item for item in items}
        lexical_rows = [lexical_metrics(by_id[r["id"]], r) for r in answered]
        lexical = {
            metric: round(mean(row[metric] for row in lexical_rows), 4) if lexical_rows else 0.0
            for metric in METRIC_NAMES
        }
        latency = latency_stats([r.get("latency_ms", 0) for r in results])

        ragas_scores = None
        if args.ragas:
            ragas_scores, _, error = await asyncio.to_thread(run_ragas_metrics, items, results)
            if error:
                print(f"  Ragas skipped: {error}")

        row = {
            "label": label,
            "top_k": config["top_k"],
            "rerank": config["rerank"],
            "questions": len(results),
            "answered": len(answered),
            **{f"lexical_{k}": v for k, v in lexical.items()},
            **{f"ragas_{k}": v for k, v in (ragas_scores or {}).items()},
            "avg_latency_ms": latency["avg_ms"],
            "p95_latency_ms": latency["p95_ms"],
            "latency": latency,
            "latency_by_category": category_latency(results),
        }
        rows.append(row)
        details.append({"config": config, "results": results})

    timestamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_at": timestamp,
        "base_url": args.base_url,
        "dataset": args.dataset,
        "rows": rows,
    }
    save_json(out_dir / f"experiments_{args.tag}_{timestamp}.json", payload)
    save_json(out_dir / f"experiments_latest_{args.tag}.json", payload)

    markdown = _render(rows)
    (out_dir / f"experiments_latest_{args.tag}.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)
    print(f"Saved results to {out_dir}")
    return 0


def _metric(row: dict, name: str) -> str:
    prefix = "ragas_" if any(key.startswith("ragas_") for key in row) else "lexical_"
    value = row.get(f"{prefix}{name}")
    return f"{value:.4f}" if isinstance(value, (int, float)) else "n/a"


def _render(rows: list[dict]) -> str:
    lines = [
        "| Config | Faithfulness | Relevancy | Precision | Recall | Correctness | Avg latency | P95 latency |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['label']} | {_metric(row, 'faithfulness')} | {_metric(row, 'answer_relevancy')} | "
            f"{_metric(row, 'context_precision')} | {_metric(row, 'context_recall')} | "
            f"{_metric(row, 'answer_correctness')} | "
            f"{row['avg_latency_ms']:.0f} ms | {row['p95_latency_ms']:.0f} ms |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--base-url", default=os.getenv("GATEWAY_URL", "http://localhost:8080"))
    parser.add_argument("--top-k", default="3,5,10")
    parser.add_argument("--rerank", default="both")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--tag", default="matrix")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--ragas", action="store_true", help="also compute Ragas metrics per config (slow)")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
