# RAGOps evaluation – groq_live_gptoss

- Run: 2026-12-11T06:17:40.733520+00:00
- Configuration: top_k=5, rerank=None
- Questions: 50

## Quality metrics

| Metric | Lexical fallback | Ragas |
|---|---:|---:|
| Faithfulness | 0.7946 | n/a |
| Answer Relevancy | 0.3754 | n/a |
| Context Precision | 0.4571 | n/a |
| Context Recall | 0.9123 | n/a |
| Answer Correctness | 0.6535 | n/a |

## Latency (end-to-end client measured)

| Avg | P50 | P95 | P99 |
|---:|---:|---:|---:|
| 11488 ms | 7980 ms | 37611 ms | 47070 ms |

## Abstention behaviour

| Metric | Value |
|---|---:|
| Overall abstention accuracy | 0.9000 |
| Answerable answered | 0.8750 |
| Over-abstention rate | 0.1250 |
| Unanswerable correctly abstained | 1.0000 |
| False-answer rate on unanswerable | 0.0000 |

## Latency by category

| Category | Count | Avg | P95 |
|---|---:|---:|---:|
| complex_conditional | 10 | 12296 ms | 21960 ms |
| cross_document | 10 | 13294 ms | 38029 ms |
| exclusions_limitations | 5 | 16593 ms | 38651 ms |
| irrelevant | 5 | 8222 ms | 15238 ms |
| simple_factual | 15 | 8744 ms | 36377 ms |
| unanswerable | 5 | 12654 ms | 24980 ms |

> rerank=None means the service default was used.
