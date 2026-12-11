"""Automated RAG evaluation with Ragas (plus a deterministic lexical fallback).

Examples:
    python run_ragas.py
    python run_ragas.py --base-url http://localhost:8080 --top-k 5 --no-ragas
    python run_ragas.py --tag baseline --limit 20

Environment:
    GATEWAY_URL                     default http://localhost:8080
    RAGAS_LLM_PROVIDER              groq | openai | gemini
    RAGAS_LLM_MODEL                 judge model id
    RAGAS_LLM_API_KEY / LLM_API_KEY judge API key
    EMBEDDING_MODEL                 embeddings used by Ragas (default bge-small)
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import os
import sys
from pathlib import Path
from statistics import mean

from eval_common import (
    abstention_metrics,
    category_latency,
    collect,
    latency_stats,
    lexical_metrics,
    load_dataset,
    save_json,
)

DEFAULT_DATASET = Path(__file__).resolve().parent / "dataset" / "qa.jsonl"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results"
METRIC_NAMES = ("faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness")


def _ragas_llm():
    provider = os.getenv("RAGAS_LLM_PROVIDER", "groq").lower()
    model = os.getenv("RAGAS_LLM_MODEL") or os.getenv("LLM_MODEL", "llama-3.1-8b-instant")
    api_key = os.getenv("RAGAS_LLM_API_KEY") or os.getenv("LLM_API_KEY")
    if not api_key:
        raise RuntimeError("no RAGAS_LLM_API_KEY / LLM_API_KEY configured")
    from langchain_openai import ChatOpenAI
    from ragas.llms import LangchainLLMWrapper

    base_urls = {
        "groq": "https://api.groq.com/openai/v1",
        "openai": "https://api.openai.com/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    }
    base_url = base_urls.get(provider)
    if not base_url:
        raise RuntimeError(f"unsupported RAGAS_LLM_PROVIDER: {provider}")
    llm = ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        temperature=0,
        timeout=120,
        max_retries=5,
    )
    return LangchainLLMWrapper(llm), provider, model


def _ragas_embeddings():
    from langchain_huggingface import HuggingFaceEmbeddings
    from ragas.embeddings import LangchainEmbeddingsWrapper

    model_name = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
    embeddings = HuggingFaceEmbeddings(
        model_name=model_name,
        model_kwargs={"device": os.getenv("EMBEDDING_DEVICE", "cpu")},
        encode_kwargs={"normalize_embeddings": True},
    )
    return LangchainEmbeddingsWrapper(embeddings)


def run_ragas_metrics(items: list[dict], results: list[dict]):
    """Run Ragas on answered, answerable questions. Returns (scores, df, error)."""
    try:
        import ragas.metrics as ragas_metrics
        from ragas import EvaluationDataset, evaluate
        from ragas.dataset_schema import SingleTurnSample
    except Exception as exc:  # noqa: BLE001
        return None, None, f"ragas import failed: {exc}"

    by_id = {item["id"]: item for item in items}
    samples = []
    for result in results:
        item = by_id.get(result.get("id"))
        if not item or not item.get("answerable", True):
            continue
        if result.get("abstained") or not result.get("answer"):
            continue
        retrieved = [c.get("text", "") for c in result.get("contexts", []) if c.get("text")]
        if not retrieved:
            continue
        samples.append(
            SingleTurnSample(
                user_input=item["question"],
                response=result["answer"],
                retrieved_contexts=retrieved,
                reference=item.get("reference_answer", ""),
                reference_contexts=item.get("reference_contexts", []),
            )
        )

    if not samples:
        return None, None, "no answered samples available for Ragas"

    metric_specs = []
    for name in ("Faithfulness", "AnswerRelevancy", "ContextPrecision", "ContextRecall", "AnswerCorrectness"):
        cls = getattr(ragas_metrics, name, None)
        if cls is not None:
            try:
                metric_specs.append(cls())
            except Exception:  # noqa: BLE001
                continue
    if not metric_specs:
        return None, None, "no Ragas metric classes available"

    try:
        llm, _, _ = _ragas_llm()
        embeddings = _ragas_embeddings()
    except Exception as exc:  # noqa: BLE001
        return None, None, f"could not initialise Ragas judge: {exc}"

    try:
        from ragas.run_config import RunConfig

        run_config = RunConfig(timeout=120, max_retries=5, max_wait=30, max_workers=2)
        dataset = EvaluationDataset(samples=samples)
        result = evaluate(
            dataset=dataset,
            metrics=metric_specs,
            llm=llm,
            embeddings=embeddings,
            run_config=run_config,
            raise_exceptions=False,
        )
        frame = result.to_pandas()
    except Exception as exc:  # noqa: BLE001
        return None, None, f"ragas evaluation failed: {type(exc).__name__}: {exc}"

    scores: dict[str, float] = {}
    for column in frame.columns:
        key = str(column).lower()
        if key in METRIC_NAMES:
            try:
                values = frame[column].dropna()
                if len(values):
                    scores[key] = round(float(values.mean()), 4)
            except (TypeError, ValueError):
                continue
    return scores, frame, None


async def run(args: argparse.Namespace) -> int:
    dataset_path = Path(args.dataset)
    if not dataset_path.exists():
        print(f"Dataset not found: {dataset_path}", file=sys.stderr)
        return 1
    items = load_dataset(dataset_path)
    if args.limit:
        items = items[: args.limit]

    rerank = None
    if args.rerank:
        rerank = True
    elif args.no_rerank:
        rerank = False

    print(f"Evaluating {len(items)} questions against {args.base_url} (top_k={args.top_k}, rerank={rerank})")
    started = dt.datetime.now(dt.UTC)
    results = await collect(
        args.base_url,
        items,
        top_k=args.top_k,
        rerank=rerank,
        concurrency=args.concurrency,
    )

    answerable_answered = [
        r for r in results if r.get("answerable", True) and not r.get("abstained") and not r.get("error")
    ]
    lexical_rows = []
    for result in answerable_answered:
        item = next(i for i in items if i["id"] == result["id"])
        lexical_rows.append(lexical_metrics(item, result))
    lexical_summary = {
        metric: round(mean(row[metric] for row in lexical_rows), 4) if lexical_rows else 0.0
        for metric in METRIC_NAMES
    }

    ragas_scores = None
    ragas_error = None
    ragas_frame = None
    if args.ragas:
        print("Running Ragas metrics (this calls the judge LLM and may take a few minutes)...")
        ragas_scores, ragas_frame, ragas_error = await asyncio.to_thread(run_ragas_metrics, items, results)
        if ragas_error:
            print(f"Ragas unavailable, lexical metrics only: {ragas_error}", file=sys.stderr)

    timestamp = started.strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = args.tag or "run"

    raw_path = out_dir / f"raw_{tag}_{timestamp}.json"
    save_json(raw_path, results)

    if ragas_frame is not None:
        ragas_frame.to_csv(out_dir / f"ragas_{tag}_{timestamp}.csv", index=False)

    summary = {
        "tag": tag,
        "run_at": started.isoformat(),
        "base_url": args.base_url,
        "dataset": str(dataset_path),
        "configuration": {"top_k": args.top_k, "rerank": rerank},
        "counts": {
            "questions": len(results),
            "answered_answerable": len(answerable_answered),
            "errors": sum(1 for r in results if r.get("error")),
        },
        "latency": latency_stats([r.get("latency_ms", 0) for r in results]),
        "latency_by_category": category_latency(results),
        "abstention": abstention_metrics(results),
        "lexical_metrics": lexical_summary,
        "ragas_metrics": ragas_scores,
        "ragas_error": ragas_error,
        "raw_results": str(raw_path),
    }
    summary_path = out_dir / f"summary_{tag}_{timestamp}.json"
    save_json(summary_path, summary)
    save_json(out_dir / f"latest_{tag}.json", summary)
    (out_dir / f"latest_{tag}.md").write_text(_render_markdown(summary), encoding="utf-8")

    print(_render_markdown(summary))
    print(f"\nSaved: {summary_path}\n       {out_dir / f'latest_{tag}.md'}")
    return 0


def _render_markdown(summary: dict) -> str:
    lat = summary["latency"]
    ab = summary["abstention"]
    lex = summary["lexical_metrics"]
    rag = summary.get("ragas_metrics")
    lines = [
        f"# RAGOps evaluation – {summary['tag']}",
        "",
        f"- Run: {summary['run_at']}",
        f"- Configuration: top_k={summary['configuration']['top_k']}, rerank={summary['configuration']['rerank']}",
        f"- Questions: {summary['counts']['questions']}",
        "",
        "## Quality metrics",
        "",
        "| Metric | Lexical fallback | Ragas |",
        "|---|---:|---:|",
    ]
    for name in METRIC_NAMES:
        ragas_value = f"{rag[name]:.4f}" if rag and name in rag else "n/a"
        lines.append(f"| {name.replace('_', ' ').title()} | {lex.get(name, 0):.4f} | {ragas_value} |")
    lines += [
        "",
        "## Latency (end-to-end client measured)",
        "",
        "| Avg | P50 | P95 | P99 |",
        "|---:|---:|---:|---:|",
        f"| {lat['avg_ms']:.0f} ms | {lat['p50_ms']:.0f} ms | {lat['p95_ms']:.0f} ms | {lat['p99_ms']:.0f} ms |",
        "",
        "## Abstention behaviour",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Overall abstention accuracy | {ab['overall_accuracy']:.4f} |",
        f"| Answerable answered | {ab['answerable_answered_rate']:.4f} |",
        f"| Over-abstention rate | {ab['over_abstention_rate']:.4f} |",
        f"| Unanswerable correctly abstained | {ab['unanswerable_abstained_rate']:.4f} |",
        f"| False-answer rate on unanswerable | {ab['false_answer_rate']:.4f} |",
        "",
        "## Latency by category",
        "",
        "| Category | Count | Avg | P95 |",
        "|---|---:|---:|---:|",
    ]
    for category, stats in summary["latency_by_category"].items():
        lines.append(f"| {category} | {stats['count']} | {stats['avg_ms']:.0f} ms | {stats['p95_ms']:.0f} ms |")
    if summary.get("ragas_error"):
        lines += ["", f"> Ragas note: {summary['ragas_error']}"]
    if summary["configuration"].get("rerank") is None:
        lines.append("")
        lines.append("> rerank=None means the service default was used.")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--base-url", default=os.getenv("GATEWAY_URL", "http://localhost:8080"))
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--tag", default="baseline")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--no-ragas", dest="ragas", action="store_false")
    parser.set_defaults(ragas=True)
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
