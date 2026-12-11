# RAGOps evaluation – container_mock

- Run: 2026-12-10T21:35:49.825837+00:00
- Configuration: top_k=5, rerank=None
- Questions: 50

## Quality metrics

| Metric | Lexical fallback | Ragas |
|---|---:|---:|
| Faithfulness | 0.9761 | n/a |
| Answer Relevancy | 0.2323 | n/a |
| Context Precision | 0.4450 | n/a |
| Context Recall | 0.9096 | n/a |
| Answer Correctness | 0.4026 | n/a |

## Latency (end-to-end client measured)

| Avg | P50 | P95 | P99 |
|---:|---:|---:|---:|
| 77 ms | 76 ms | 101 ms | 107 ms |

## Abstention behaviour

| Metric | Value |
|---|---:|
| Overall abstention accuracy | 0.8600 |
| Answerable answered | 1.0000 |
| Over-abstention rate | 0.0000 |
| Unanswerable correctly abstained | 0.3000 |
| False-answer rate on unanswerable | 0.7000 |

## Latency by category

| Category | Count | Avg | P95 |
|---|---:|---:|---:|
| complex_conditional | 10 | 80 ms | 99 ms |
| cross_document | 10 | 77 ms | 103 ms |
| exclusions_limitations | 5 | 82 ms | 105 ms |
| irrelevant | 5 | 73 ms | 92 ms |
| simple_factual | 15 | 73 ms | 96 ms |
| unanswerable | 5 | 76 ms | 99 ms |

> rerank=None means the service default was used.
