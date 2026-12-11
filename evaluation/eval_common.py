"""Shared helpers for the automated RAG evaluation pipeline."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from pathlib import Path
from typing import Any

import httpx

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "of", "to",
    "in", "on", "at", "by", "for", "with", "as", "and", "or", "but", "if", "then",
    "than", "that", "this", "these", "those", "it", "its", "from", "under", "what",
    "which", "who", "whom", "whose", "when", "where", "why", "how", "does", "do",
    "did", "can", "could", "should", "would", "will", "shall", "may", "might",
    "must", "not", "no", "yes", "there", "their", "they", "you", "your", "we",
    "our", "i", "me", "my", "any", "all", "each", "other", "such", "into", "about",
}

_WORD_RE = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> list[str]:
    return [word for word in _WORD_RE.findall((text or "").lower()) if word not in STOPWORDS]


def token_set(text: str) -> set[str]:
    return set(tokens(text))


def _safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def f1(predicted: set[str], reference: set[str]) -> float:
    if not predicted or not reference:
        return 0.0
    common = len(predicted & reference)
    precision = _safe_div(common, len(predicted))
    recall = _safe_div(common, len(reference))
    return _safe_div(2 * precision * recall, precision + recall)


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * p
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    weight = index - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def latency_stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0}
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 2),
        "p50_ms": round(percentile(values, 0.50), 2),
        "p95_ms": round(percentile(values, 0.95), 2),
        "p99_ms": round(percentile(values, 0.99), 2),
    }


def load_dataset(path: str | Path) -> list[dict[str, Any]]:
    items = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def contexts_from_response(response: dict[str, Any]) -> list[str]:
    return [
        chunk.get("text", "")
        for chunk in response.get("contexts", [])
        if chunk.get("text")
    ]


def lexical_metrics(item: dict[str, Any], response: dict[str, Any]) -> dict[str, float]:
    """Deterministic fallback metrics (also always reported alongside Ragas)."""
    answer = response.get("answer", "") or ""
    contexts = contexts_from_response(response)
    answer_tokens = token_set(answer)
    context_union: set[str] = set()
    for context in contexts:
        context_union |= token_set(context)

    reference = item.get("reference_answer", "")
    reference_tokens = token_set(reference)
    reference_context_text = " ".join(item.get("reference_contexts", []))
    reference_union = token_set(reference_context_text) | reference_tokens

    faithfulness = _safe_div(len(answer_tokens & context_union), len(answer_tokens))
    answer_relevancy = f1(token_set(item.get("question", "")), answer_tokens)
    answer_correctness = f1(answer_tokens, reference_tokens)

    relevant_retrieved = 0
    for context in contexts:
        context_tokens = token_set(context)
        overlap = _safe_div(len(context_tokens & reference_union), len(context_tokens))
        if overlap >= 0.15:
            relevant_retrieved += 1
    context_precision = _safe_div(relevant_retrieved, len(contexts))
    context_recall = _safe_div(len(reference_union & context_union), len(reference_union))

    return {
        "faithfulness": round(faithfulness, 4),
        "answer_relevancy": round(answer_relevancy, 4),
        "context_precision": round(context_precision, 4),
        "context_recall": round(context_recall, 4),
        "answer_correctness": round(answer_correctness, 4),
    }


async def query_one(
    client: httpx.AsyncClient,
    base_url: str,
    item: dict[str, Any],
    top_k: int | None = None,
    rerank: bool | None = None,
    use_cache: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"question": item["question"], "use_cache": use_cache}
    if top_k is not None:
        payload["top_k"] = top_k
    if rerank is not None:
        payload["rerank"] = rerank

    started = time.perf_counter()
    try:
        response = await client.post(f"{base_url.rstrip('/')}/query", json=payload)
        latency_ms = (time.perf_counter() - started) * 1000
        response.raise_for_status()
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        latency_ms = (time.perf_counter() - started) * 1000
        return {
            **item,
            "answer": "",
            "contexts": [],
            "citations": [],
            "abstained": True,
            "abstain_reason": "request_error",
            "error": f"{type(exc).__name__}: {exc}",
            "latency_ms": round(latency_ms, 2),
        }

    data.update(
        {
            "id": item["id"],
            "category": item.get("category", "unknown"),
            "question": item["question"],
            "reference_answer": item.get("reference_answer", ""),
            "reference_contexts": item.get("reference_contexts", []),
            "source_docs": item.get("source_docs", []),
            "answerable": bool(item.get("answerable", True)),
            "expected_abstain": bool(item.get("expected_abstain", False)),
            "latency_ms": round(latency_ms, 2),
        }
    )
    return data


async def collect(
    base_url: str,
    items: list[dict[str, Any]],
    top_k: int | None = None,
    rerank: bool | None = None,
    concurrency: int = 4,
    timeout: float = 180.0,
) -> list[dict[str, Any]]:
    semaphore = asyncio.Semaphore(max(1, concurrency))
    limits = httpx.Limits(max_connections=concurrency + 4, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
        # Warm the connection pools, embedding model and caches so the first
        # measured configuration is not systematically slower.
        warmup = {"question": items[0]["question"]} if items else {"question": "health check"}
        try:
            await client.post(f"{base_url.rstrip('/')}/query", json={**warmup, "use_cache": False})
        except Exception:  # noqa: BLE001
            pass

        async def _one(item: dict[str, Any]) -> dict[str, Any]:
            async with semaphore:
                return await query_one(client, base_url, item, top_k=top_k, rerank=rerank)

        return await asyncio.gather(*[_one(item) for item in items])


def abstention_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    answerable = [r for r in results if r.get("answerable", True)]
    unanswerable = [r for r in results if not r.get("answerable", True)]
    answered_ok = sum(1 for r in answerable if not r.get("abstained"))
    abstained_ok = sum(1 for r in unanswerable if r.get("abstained"))
    correct = answered_ok + abstained_ok
    return {
        "answerable_count": len(answerable),
        "unanswerable_count": len(unanswerable),
        "overall_accuracy": round(_safe_div(correct, len(results)), 4),
        "answerable_answered_rate": round(_safe_div(answered_ok, len(answerable)), 4),
        "over_abstention_rate": round(_safe_div(len(answerable) - answered_ok, len(answerable)), 4),
        "unanswerable_abstained_rate": round(_safe_div(abstained_ok, len(unanswerable)), 4),
        "false_answer_rate": round(_safe_div(len(unanswerable) - abstained_ok, len(unanswerable)), 4),
    }


def category_latency(results: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    grouped: dict[str, list[float]] = {}
    for result in results:
        grouped.setdefault(result.get("category", "unknown"), []).append(float(result.get("latency_ms", 0)))
    return {category: latency_stats(values) for category, values in sorted(grouped.items())}


def save_json(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
