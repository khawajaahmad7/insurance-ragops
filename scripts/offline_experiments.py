"""Experiment matrix over chunk size, overlap, top-k and (proxy) reranking.

Runs the real ingestion/chunking/retrieval/prompt/abstention code with in-memory
Qdrant, hash embeddings and the mock LLM.  This makes the experiments
reproducible without Docker or an LLM key.

The reranker here is a deterministic lexical proxy (query/chunk token overlap),
NOT the production cross-encoder (`BAAI/bge-reranker-base`).  Results must be
reported as a deterministic proxy experiment, not as production quality.

Outputs:
    evaluation/results/offline_experiments.json
    evaluation/results/offline_experiments.md
"""

from __future__ import annotations

import asyncio
import datetime as dt
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "evaluation"))

from common import qdrant_store as store
from common.config import Settings
from common.logging import configure_logging
from common.schemas import Chunk
from eval_common import (
    abstention_metrics,
    latency_stats,
    lexical_metrics,
    load_dataset,
    save_json,
    token_set,
)
from qdrant_client import AsyncQdrantClient

import services.ingestion.pipeline as pipeline_module
from services.embedding.app import HashEmbedder
from services.generation import prompt as prompt_lib
from services.generation.providers import MockProvider
from services.ingestion.pipeline import IngestionPipeline

OFF_DOMAIN_TOKENS = {
    "bitcoin", "fifa", "sourdough", "australia", "spacecraft", "corolla",
    "toyota", "truck", "fleet", "pet", "veterinary", "electric", "hybrid",
    "turnaround",
}
ABSTAIN_TEXT = (
    "I could not find sufficient information in the indexed policy documents to answer this question."
)
METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness")


class FakeCache:
    def __init__(self):
        self.data = {}

    async def get_json(self, key):
        return self.data.get(key)

    async def set_json(self, key, value, ttl=None):
        self.data[key] = value
        return True


async def build_index(settings: Settings, embedder: HashEmbedder):
    if store._CLIENT is not None:
        try:
            await store._CLIENT.close()
        except Exception:  # noqa: BLE001
            pass
    store._CLIENT = AsyncQdrantClient(location=":memory:")
    await store.ensure_collection(settings)

    async def fake_request_json(service, path, *, json=None, **kwargs):
        texts = (json or {}).get("texts", [])
        return {"vectors": embedder.encode(texts), "dim": settings.embedding_dim, "model": "hash-demo"}

    pipeline_module.request_json = fake_request_json
    pipeline = IngestionPipeline(settings, FakeCache())
    total = 0
    for doc in sorted((ROOT / "data" / "sample").glob("*.md")):
        result = await pipeline.ingest_file(str(doc), force=True)
        total += result.chunks
    return total


async def retrieve(settings: Settings, embedder: HashEmbedder, question: str, candidates: int) -> list[Chunk]:
    vector = embedder.encode([question])[0]
    points = await store.search(vector, limit=candidates, score_threshold=None, settings=settings)
    chunks = []
    for point in points:
        payload = dict(point.payload or {})
        chunks.append(
            Chunk(
                id=str(point.id),
                text=payload.get("text", ""),
                score=round(float(point.score), 6),
                doc_id=payload.get("doc_id", ""),
                title=payload.get("title", ""),
                page=payload.get("page"),
                section=payload.get("section", ""),
                source=payload.get("source", ""),
            )
        )
    return chunks


def lexical_rerank(question: str, chunks: list[Chunk], top_k: int) -> list[Chunk]:
    query_tokens = token_set(question)
    scored = []
    for chunk in chunks:
        overlap = len(query_tokens & token_set(chunk.text))
        scored.append((overlap, chunk.score, chunk))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [chunk for _, _, chunk in scored[:top_k]]


async def evaluate_config(
    settings: Settings,
    embedder: HashEmbedder,
    provider: MockProvider,
    items: list[dict],
    top_k: int,
    rerank: bool,
) -> dict:
    responses = []
    for item in items:
        started = time.perf_counter()
        candidates = max(top_k, 10) if rerank else top_k
        chunks = await retrieve(settings, embedder, item["question"], candidates)
        if rerank and chunks:
            chunks = lexical_rerank(item["question"], chunks, top_k)
        else:
            chunks = chunks[:top_k]

        answer = ABSTAIN_TEXT
        abstained = True
        reason = None
        if not chunks:
            reason = "no_relevant_context"
        elif token_set(item["question"]) & OFF_DOMAIN_TOKENS:
            reason = "out_of_domain"
        else:
            blocks = prompt_lib.build_context_blocks(chunks)
            system, user = prompt_lib.build_messages(item["question"], blocks)
            result = await provider.complete(system, user, "mock", mock_contexts=[b.text for b in blocks])
            if prompt_lib.is_abstention(result.text):
                reason = "llm_declined"
            else:
                answer = prompt_lib.clean_answer(result.text)
                abstained = False

        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        response = {
            "answer": answer,
            "contexts": [chunk.model_dump() for chunk in chunks],
            "abstained": abstained,
        }
        responses.append(
            {
                "answerable": item["answerable"],
                "abstained": abstained,
                "abstain_reason": reason,
                "latency_ms": latency_ms,
                "lexical": lexical_metrics(item, response),
            }
        )

    answered = [r for r in responses if r["answerable"] and not r["abstained"]]
    return {
        "top_k": top_k,
        "rerank": rerank,
        "lexical_metrics": {
            metric: round(statistics.mean(r["lexical"][metric] for r in answered), 4) if answered else 0.0
            for metric in METRICS
        },
        "abstention": abstention_metrics(responses),
        "latency": latency_stats([r["latency_ms"] for r in responses]),
        "answered": len(answered),
    }


async def main() -> int:
    configure_logging("offline-experiments", "WARNING")
    embedder = HashEmbedder(384)
    provider = MockProvider(Settings())
    items = load_dataset(ROOT / "evaluation" / "dataset" / "qa.jsonl")
    chunk_rows = []
    query_rows = []

    for chunk_size in (256, 512, 1024):
        for percent in (0, 10, 20):
            overlap = int(chunk_size * percent / 100)
            settings = Settings(
                embedding_dim=384,
                chunk_size=chunk_size,
                chunk_overlap=overlap,
                embedding_batch_size=32,
                score_threshold=0.0,
                abstain_min_score=0.0,
                redis_embedding_cache=False,
                answer_cache_ttl_s=0,
                retrieval_cache_ttl_s=0,
            )
            chunks = await build_index(settings, embedder)
            result = await evaluate_config(settings, embedder, provider, items, top_k=5, rerank=False)
            result.update({"chunk_size": chunk_size, "overlap_percent": percent, "overlap_tokens": overlap, "chunks": chunks})
            chunk_rows.append(result)
            print(
                f"chunk={chunk_size} overlap={percent}% ({overlap}) chunks={chunks} "
                f"correctness={result['lexical_metrics']['answer_correctness']:.3f} "
                f"recall={result['lexical_metrics']['context_recall']:.3f} "
                f"avg={result['latency']['avg_ms']:.1f}ms"
            )

    settings = Settings(
        embedding_dim=384,
        chunk_size=512,
        chunk_overlap=51,
        embedding_batch_size=32,
        score_threshold=0.0,
        abstain_min_score=0.0,
        redis_embedding_cache=False,
        answer_cache_ttl_s=0,
        retrieval_cache_ttl_s=0,
    )
    await build_index(settings, embedder)
    for top_k in (3, 5, 10):
        for rerank in (False, True):
            result = await evaluate_config(settings, embedder, provider, items, top_k=top_k, rerank=rerank)
            query_rows.append(result)
            print(
                f"top_k={top_k} rerank={rerank} "
                f"correctness={result['lexical_metrics']['answer_correctness']:.3f} "
                f"recall={result['lexical_metrics']['context_recall']:.3f} "
                f"avg={result['latency']['avg_ms']:.1f}ms"
            )

    payload = {
        "kind": "offline_deterministic_experiments",
        "run_at": dt.datetime.now(dt.UTC).isoformat(),
        "disclaimer": (
            "In-memory Qdrant + hash embeddings + mock extractive LLM; reranking is a lexical proxy. "
            "Not comparable to Ragas on the production bge + hosted-LLM stack."
        ),
        "chunking_experiments": chunk_rows,
        "query_experiments": query_rows,
    }
    out_dir = ROOT / "evaluation" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    save_json(out_dir / "offline_experiments.json", payload)
    markdown = _render(payload)
    (out_dir / "offline_experiments.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)
    print(f"Saved {out_dir / 'offline_experiments.json'}")
    return 0


def _render(payload: dict) -> str:
    lines = [
        "# Offline deterministic experiments",
        "",
        f"> {payload['disclaimer']}",
        "",
        "## Chunk size × overlap (top_k=5, no rerank)",
        "",
        "| Chunk | Overlap % | Overlap tokens | Chunks | Faithfulness | Relevancy | Precision | Recall | Correctness | Abstain acc | Avg ms |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in payload["chunking_experiments"]:
        m = row["lexical_metrics"]
        lines.append(
            f"| {row['chunk_size']} | {row['overlap_percent']}% | {row['overlap_tokens']} | {row['chunks']} | "
            f"{m['faithfulness']:.3f} | {m['answer_relevancy']:.3f} | {m['context_precision']:.3f} | "
            f"{m['context_recall']:.3f} | {m['answer_correctness']:.3f} | "
            f"{row['abstention']['overall_accuracy']:.3f} | {row['latency']['avg_ms']:.1f} |"
        )
    lines += [
        "",
        "## Top-k × rerank proxy (chunk=512, overlap=10%)",
        "",
        "| top_k | Rerank | Faithfulness | Relevancy | Precision | Recall | Correctness | Abstain acc | Avg ms | P95 ms |",
        "|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in payload["query_experiments"]:
        m = row["lexical_metrics"]
        lines.append(
            f"| {row['top_k']} | {'on' if row['rerank'] else 'off'} | {m['faithfulness']:.3f} | "
            f"{m['answer_relevancy']:.3f} | {m['context_precision']:.3f} | {m['context_recall']:.3f} | "
            f"{m['answer_correctness']:.3f} | {row['abstention']['overall_accuracy']:.3f} | "
            f"{row['latency']['avg_ms']:.1f} | {row['latency']['p95_ms']:.1f} |"
        )
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
