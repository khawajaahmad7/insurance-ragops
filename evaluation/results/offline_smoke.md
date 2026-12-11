# Offline deterministic RAG smoke test

> In-memory Qdrant + hash embeddings + mock extractive generator. Lexical metrics only; NOT representative of the deployed bge-small + hosted-LLM system.

## Ingestion

- Documents: 3
- Chunks / vectors: 28
- Elapsed: 0.0161 s (1739.34 chunks/s)

## Quality (lexical fallback metrics, answered answerable questions only)

| Metric | Value |
|---|---:|
| Faithfulness | 0.9670 |
| Answer Relevancy | 0.2470 |
| Context Precision | 0.2800 |
| Context Recall | 0.7602 |
| Answer Correctness | 0.3418 |

## Abstention

| Metric | Value |
|---|---:|
| Overall accuracy | 1.0000 |
| Answerable answered | 1.0000 |
| Unanswerable correctly abstained | 1.0000 |
| False-answer rate | 0.0000 |

## Latency

| Avg | P50 | P95 | P99 |
|---:|---:|---:|---:|
| 42.87 ms | 46.59 ms | 77.27 ms | 85.96 ms |
