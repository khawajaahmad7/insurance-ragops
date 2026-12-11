# RAGOps evaluation – live_mock

- Run: 2026-12-10T20:41:21.479100+00:00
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
| 139 ms | 136 ms | 189 ms | 235 ms |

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
| complex_conditional | 10 | 125 ms | 149 ms |
| cross_document | 10 | 145 ms | 189 ms |
| exclusions_limitations | 5 | 141 ms | 161 ms |
| irrelevant | 5 | 133 ms | 141 ms |
| simple_factual | 15 | 148 ms | 228 ms |
| unanswerable | 5 | 129 ms | 152 ms |

> rerank=None means the service default was used.
