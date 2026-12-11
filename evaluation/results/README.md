# Evaluation results

## Real Groq LLM + Ragas (primary quality result)

| File | Description |
|------|-------------|
| `latest_groq_baseline.md` / `.json` | Full 50-question run with a real LLM and Ragas judge. Ragas: faithfulness 0.9444, relevancy 0.9256, precision 1.0000, recall 1.0000, correctness 0.8556; 10/10 correct abstentions. Four answerable requests were 429-limited by the free Groq tier, so batch latency is not representative. |
| `ragas_groq_baseline_*.csv` | Per-sample Ragas scores. |
| `raw_groq_baseline_*.json` | Per-question answers, contexts and timings. |
| `latest_groq_live_gptoss.md` / `.json` | Hosted-model (`gpt-oss-120b`) 50-question run without the Ragas judge, for real-LLM latency/abstention. |
| `raw_groq_live_gptoss_*.json` | Raw responses for the hosted-model run. |

The recorded Ragas quality run used `qwen/qwen3.8-27b` for generation and as the
judge before its free daily quota was exhausted. The hosted demo uses
`openai/gpt-oss-120b` with an `allam-2-7b` fallback and a 6 RPM throttle.

## Mock / offline results (infrastructure only)

| File | Description |
|------|-------------|
| `offline_smoke.json` / `.md` | In-memory Qdrant + hash embeddings + mock LLM; validates pipeline mechanics. |
| `offline_experiments.json` / `.md` | Chunk-size/overlap and top-k/rerank proxy matrix. |
| `latest_live_mock.md` / `.json` | Live stack with real bge + Qdrant but mock generation (caches disabled). |
| `experiments_latest_live_mock.*` | Live top-k matrix with mock generation. |
| `experiments_latest_live_rerank.*` | Live cross-encoder rerank comparison; CPU latency is high. |
| `latest_container_mock.*` | The evaluation harness executed inside the `evaluation` Docker container. |

## Reproduce

```bash
docker compose up --build -d
python scripts/seed_ingestion.py --path /data/sample
docker compose --profile eval run --rm evaluation python run_ragas.py --tag groq_baseline
```

Set `LLM_PROVIDER=groq`, `LLM_MODEL`, `RAGAS_LLM_MODEL` and the API keys in
`.env`. On the free Groq tier, expect 200k tokens/day and per-minute limits; use
`LLM_MAX_RPM` and the answer cache or a paid tier.
