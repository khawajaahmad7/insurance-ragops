"""Locust load test for the RAGOps gateway.

Run the web UI:
    docker compose --profile load-testing up -d locust
    open http://localhost:8089

Run headless:
    docker compose --profile load-testing run --rm locust \
      -f /mnt/locust/locustfile.py --host http://gateway:8000 \
      --headless -u 25 -r 5 -t 3m --csv /mnt/locust/results

Staged scenario (baseline -> peak) by setting LOCUST_STAGES, e.g.:
    LOCUST_STAGES="1:30,10:60,25:60,50:60,100:60"
"""

from __future__ import annotations

import os
import random

from locust import HttpUser, between, task

ANSWERABLE = [
    "What risks are covered under the motor insurance policy?",
    "What are the major exclusions under the home insurance policy?",
    "Does international travel insurance cover medical emergencies?",
    "What documents are required to submit a motor insurance claim?",
    "Does motor insurance cover damage caused by flooding?",
    "What is the difference between domestic and international travel insurance coverage?",
    "Under what circumstances can an insurance claim be rejected?",
    "Does home insurance cover theft? What conditions apply?",
    "What is the third-party property damage limit under motor insurance?",
    "What is the international emergency medical expense limit?",
    "How much jewellery is covered under the home contents policy?",
    "What is the claims notification period for home insurance?",
    "Are pre-existing medical conditions covered by travel insurance?",
    "What are the main exclusions in the travel insurance policy?",
    "Compare the claim notification deadlines across the policies.",
]

UNANSWERABLE = [
    "What is the annual premium for insuring a 2019 Toyota Corolla?",
    "What is the maximum coverage available for a commercial truck fleet?",
    "What is the claims settlement turnaround time in business days?",
]

IRRELEVANT = [
    "What is the price of Bitcoin today?",
    "Who won the 2022 FIFA World Cup?",
    "How do I bake sourdough bread at home?",
]

USE_CACHE = os.getenv("LOADTEST_USE_CACHE", "false").lower() == "true"


class RAGUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def _ask(self, question: str, name: str) -> None:
        payload = {"question": question, "use_cache": USE_CACHE}
        with self.client.post("/query", json=payload, name=name, catch_response=True, timeout=180) as response:
            if response.status_code != 200:
                response.failure(f"HTTP {response.status_code}: {response.text[:160]}")
                return
            try:
                data = response.json()
            except ValueError:
                response.failure("invalid JSON")
                return
            if not data.get("answer"):
                response.failure("empty answer")
            elif not data.get("abstained") and not data.get("citations"):
                response.failure("answer without citations")
            else:
                response.success()

    @task(8)
    def answerable_question(self) -> None:
        self._ask(random.choice(ANSWERABLE), "POST /query [answerable]")

    @task(1)
    def unanswerable_question(self) -> None:
        self._ask(random.choice(UNANSWERABLE), "POST /query [unanswerable]")

    @task(1)
    def irrelevant_question(self) -> None:
        self._ask(random.choice(IRRELEVANT), "POST /query [irrelevant]")

    @task(1)
    def health(self) -> None:
        self.client.get("/health", name="GET /health")


def _parse_stages(raw: str):
    stages = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        users, _, duration = part.partition(":")
        stages.append((int(duration or 60), int(users)))
    return stages


_STAGES = _parse_stages(os.getenv("LOCUST_STAGES", ""))

if _STAGES:
    from locust import LoadTestShape

    class StageShape(LoadTestShape):
        """Users ramp defined by LOCUST_STAGES='1:30,10:60,25:60,50:60,100:60'."""

        def tick(self):
            run_time = self.get_run_time()
            elapsed = 0
            for duration, users in _STAGES:
                if run_time < elapsed + duration:
                    return users, max(1, users // 5)
                elapsed += duration
            return None
