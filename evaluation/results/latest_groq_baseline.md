# RAGOps evaluation – groq_baseline

- Run: 2026-12-11T05:47:14.249505+00:00
- Configuration: top_k=5, rerank=None
- Questions: 50

## Quality metrics

| Metric | Lexical fallback | Ragas |
|---|---:|---:|
| Faithfulness | 0.8615 | 0.9444 |
| Answer Relevancy | 0.3576 | 0.9256 |
| Context Precision | 0.4278 | 1.0000 |
| Context Recall | 0.9155 | 1.0000 |
| Answer Correctness | 0.6846 | 0.8556 |

## Latency (end-to-end client measured)

| Avg | P50 | P95 | P99 |
|---:|---:|---:|---:|
| 12288 ms | 7500 ms | 42674 ms | 46679 ms |

## Abstention behaviour

| Metric | Value |
|---|---:|
| Overall abstention accuracy | 0.9200 |
| Answerable answered | 0.9000 |
| Over-abstention rate | 0.1000 |
| Unanswerable correctly abstained | 1.0000 |
| False-answer rate on unanswerable | 0.0000 |

## Latency by category

| Category | Count | Avg | P95 |
|---|---:|---:|---:|
| complex_conditional | 10 | 13410 ms | 29380 ms |
| cross_document | 10 | 12000 ms | 33583 ms |
| exclusions_limitations | 5 | 14778 ms | 37318 ms |
| irrelevant | 5 | 7190 ms | 10558 ms |
| simple_factual | 15 | 12114 ms | 34341 ms |
| unanswerable | 5 | 13750 ms | 33623 ms |

> rerank=None means the service default was used.
