# Load testing

Two complementary harnesses are provided:

| Tool | Purpose |
|------|---------|
| `locustfile.py` | Interactive/headless Locust test with answerable, unanswerable and irrelevant questions. |
| `bench_replicas.py` | Closed-loop benchmark used to compare 1, 2 and 4 replicas of each service. |

## Scenarios

| Scenario | Concurrent users |
|----------|-----------------:|
| Baseline | 1 |
| Light | 10 |
| Moderate | 25 |
| High | 50 |
| Peak | 100 |

## Locust (web UI)

```bash
docker compose --profile load-testing up -d locust
# http://localhost:8089  (host = http://gateway:8000)
```

## Locust (headless)

```bash
docker compose --profile load-testing run --rm locust \
  -f /mnt/locust/locustfile.py --host http://gateway:8000 \
  --headless -u 25 -r 5 -t 3m --csv /mnt/locust/results/moderate
```

Staged ramp (baseline → peak):

```bash
docker compose --profile load-testing run --rm -e LOCUST_STAGES="1:30,10:60,25:60,50:60,100:60" locust \
  -f /mnt/locust/locustfile.py --host http://gateway:8000 --headless --csv /mnt/locust/results/stages
```

## Replica comparison

```powershell
# Windows: scales retrieval/generation/gateway/embedding to 1, 2 and 4 replicas
.\scripts\scale_bench.ps1 -Replicas 1,2,4 -Concurrency 25 -Duration 60
```

```bash
# Cross-platform manual loop
for n in 1 2 4; do
  docker compose up -d --scale retrieval=$n --scale generation=$n --scale gateway=$n
  sleep 20
  python load-testing/bench_replicas.py --replicas $n --concurrency 25 --duration 60 \
    --output load-testing/results/replicas_${n}.json
done
```

Results are written to `load-testing/results/`. The default `LLM_PROVIDER=mock`
keeps infrastructure tests free; real end-to-end results must be reported
separately from mock runs.
