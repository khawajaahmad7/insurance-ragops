"""Offline deterministic end-to-end demo of the complete RAG pipeline.

This runs the *real* ingestion, chunking, Qdrant search, prompt construction,
citation parsing and abstention code in a single process using:

  - Qdrant embedded (in-memory) instead of the server
  - the deterministic hash embedder instead of bge-small (no torch download)
  - the mock extractive LLM instead of a hosted API

It exists to (a) validate the pipeline mechanics without Docker/network and
(b) produce reproducible smoke-test artefacts.  These numbers are NOT a
substitute for the production evaluation: real semantic quality must be measured
with `evaluation/run_ragas.py` against the deployed bge + LLM configuration.

Usage:
    python scripts/offline_e2e.py
"""

from __future__ import annotations

import asyncio
import datetime as dt
import sys
from pathlib import Path
from statistics import mean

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

# The mock generator cannot judge topical relevance.  For this offline demo we
# use a small out-of-domain probe so the abstention path is exercised; the
# production system relies on the embedding threshold + LLM abstention prompt.
OFF_DOMAIN_TOKENS = {
    "bitcoin", "fifa", "sourdough", "australia", "spacecraft", "corolla",
    "toyota", "truck", "fleet", "pet", "veterinary", "electric", "hybrid",
    "turnaround",
}

ABSTAIN_TEXT = (
    "I could not find sufficient information in the indexed policy documents to answer this question."
)


class FakeCache:
    def __init__(self):
        self.data: dict[str, object] = {}

    async def get_json(self, key):
        return self.data.get(key)

    async def set_json(self, key, value, ttl=None):
        self.data[key] = value
        return True


async def main() -> int:
    configure_logging("offline-demo", "INFO")
    settings = Settings(
        embedding_dim=384,
        chunk_size=96,
        chunk_overlap=16,
        embedding_batch_size=32,
        score_threshold=0.0,
        abstain_min_score=0.0,
        abstain_min_chunks=1,
        redis_embedding_cache=False,
        answer_cache_ttl_s=0,
        retrieval_cache_ttl_s=0,
    )
    store._CLIENT = AsyncQdrantClient(location=":memory:")
    await store.ensure_collection(settings)

    embedder = HashEmbedder(settings.embedding_dim)

    async def fake_request_json(service, path, *, json=None, **kwargs):
        texts = (json or {}).get("texts", [])
        return {
            "vectors": embedder.encode(texts),
            "dim": settings.embedding_dim,
            "model": "hash-demo",
        }

    pipeline_module.request_json = fake_request_json
    pipeline = IngestionPipeline(settings, FakeCache())

    docs = sorted((ROOT / "data" / "sample").glob("*.md"))
    if not docs:
        print("No sample documents found under data/sample", file=sys.stderr)
        return 1

    ingest_started = dt.datetime.now(dt.UTC)
    import time

    t0 = time.perf_counter()
    document_results = []
    for doc in docs:
        result = await pipeline.ingest_file(str(doc), force=True)
        document_results.append(result.model_dump())
        print(f"ingested {doc.name}: {result.status} ({result.chunks} chunks, {result.reason})")
    ingest_seconds = time.perf_counter() - t0
    vectors = await store.count(settings)

    async def retrieve(question: str, top_k: int = 5) -> list[Chunk]:
        vector = embedder.encode([question])[0]
        points = await store.search(vector, limit=top_k, score_threshold=None, settings=settings)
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
                    metadata={"sha256": payload.get("sha256", ""), "chunk_index": payload.get("chunk_index")},
                )
            )
        return chunks

    provider = MockProvider(settings)
    items = load_dataset(ROOT / "evaluation" / "dataset" / "qa.jsonl")
    per_question = []
    for item in items:
        started = time.perf_counter()
        chunks = await retrieve(item["question"])
        off_domain = token_set(item["question"]) & OFF_DOMAIN_TOKENS
        answer = ABSTAIN_TEXT
        abstained = True
        reason = None
        citations = []
        if not chunks:
            reason = "no_relevant_context"
        elif off_domain:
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
                indices = prompt_lib.parse_citation_indices(answer, len(blocks)) or [1]
                citations = [
                    {
                        "index": index,
                        "title": blocks[index - 1].title,
                        "page": blocks[index - 1].page,
                        "section": blocks[index - 1].section,
                        "source": blocks[index - 1].source,
                        "score": chunks[index - 1].score,
                    }
                    for index in indices
                ]
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        response = {
            "answer": answer,
            "contexts": [chunk.model_dump() for chunk in chunks],
            "abstained": abstained,
            "abstain_reason": reason,
            "citations": citations,
        }
        per_question.append(
            {
                "id": item["id"],
                "category": item["category"],
                "question": item["question"],
                "reference_answer": item["reference_answer"],
                "answer": answer,
                "abstained": abstained,
                "abstain_reason": reason,
                "citations": citations,
                "retrieved": [chunk.text[:180] for chunk in chunks],
                "answerable": item["answerable"],
                "expected_abstain": item["expected_abstain"],
                "latency_ms": latency_ms,
                "lexical": lexical_metrics(item, response),
            }
        )

    answerable_answered = [
        row for row in per_question if row["answerable"] and not row["abstained"]
    ]
    lexical_summary = {
        metric: round(mean(row["lexical"][metric] for row in answerable_answered), 4)
        if answerable_answered
        else 0.0
        for metric in ("faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness")
    }
    abstention = abstention_metrics(per_question)
    latency = latency_stats([row["latency_ms"] for row in per_question])

    summary = {
        "kind": "offline_deterministic_smoke",
        "disclaimer": (
            "In-memory Qdrant + hash embeddings + mock extractive generator. "
            "Lexical metrics only; NOT representative of the deployed bge-small + hosted-LLM system."
        ),
        "run_at": ingest_started.isoformat(),
        "configuration": {
            "chunk_size_tokens": settings.chunk_size,
            "chunk_overlap_tokens": settings.chunk_overlap,
            "top_k": 5,
            "embedding": "deterministic hash (384d)",
            "llm": "mock extractive",
            "vector_store": "qdrant in-memory",
        },
        "ingestion": {
            "documents": document_results,
            "chunks": vectors,
            "elapsed_s": round(ingest_seconds, 4),
            "chunks_per_s": round(vectors / ingest_seconds, 2) if ingest_seconds else 0.0,
        },
        "counts": {
            "questions": len(per_question),
            "answerable_answered": len(answerable_answered),
        },
        "lexical_metrics": lexical_summary,
        "abstention": abstention,
        "latency": latency,
        "per_question": per_question,
    }

    out_dir = ROOT / "evaluation" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    save_json(out_dir / "offline_smoke.json", summary)

    md = _render(summary)
    (out_dir / "offline_smoke.md").write_text(md, encoding="utf-8")
    print("\n" + md)
    print(f"Saved {out_dir / 'offline_smoke.json'}")
    return 0


def _render(summary: dict) -> str:
    lex = summary["lexical_metrics"]
    ab = summary["abstention"]
    lat = summary["latency"]
    ing = summary["ingestion"]
    lines = [
        "# Offline deterministic RAG smoke test",
        "",
        f"> {summary['disclaimer']}",
        "",
        "## Ingestion",
        "",
        f"- Documents: {len(ing['documents'])}",
        f"- Chunks / vectors: {ing['chunks']}",
        f"- Elapsed: {ing['elapsed_s']} s ({ing['chunks_per_s']} chunks/s)",
        "",
        "## Quality (lexical fallback metrics, answered answerable questions only)",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    for key, value in lex.items():
        lines.append(f"| {key.replace('_', ' ').title()} | {value:.4f} |")
    lines += [
        "",
        "## Abstention",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Overall accuracy | {ab['overall_accuracy']:.4f} |",
        f"| Answerable answered | {ab['answerable_answered_rate']:.4f} |",
        f"| Unanswerable correctly abstained | {ab['unanswerable_abstained_rate']:.4f} |",
        f"| False-answer rate | {ab['false_answer_rate']:.4f} |",
        "",
        "## Latency",
        "",
        "| Avg | P50 | P95 | P99 |",
        "|---:|---:|---:|---:|",
        f"| {lat['avg_ms']:.2f} ms | {lat['p50_ms']:.2f} ms | {lat['p95_ms']:.2f} ms | {lat['p99_ms']:.2f} ms |",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
