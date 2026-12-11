SHELL := /bin/bash

.PHONY: up down logs ps seed query test lint eval experiments load scale offline fault clean

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f --tail=200

ps:
	docker compose ps

seed:
	python scripts/seed_ingestion.py --path /data/sample

query:
	curl -s -X POST http://localhost:8080/query \
		-H "Content-Type: application/json" \
		-d '{"question":"Does motor insurance cover flood damage?"}' | python -m json.tool

test:
	pytest -q

eval:
	docker compose --profile eval run --rm evaluation python run_ragas.py --tag baseline

experiments:
	docker compose --profile eval run --rm evaluation python run_experiments.py --top-k 3,5,10 --rerank both

load:
	docker compose --profile load-testing up -d locust

scale:
	docker compose up -d --scale retrieval=4 --scale generation=4 --scale gateway=4

offline:
	python scripts/offline_e2e.py
	python scripts/offline_experiments.py

fault:
	python scripts/fault_tolerance.py

clean:
	docker compose down -v
