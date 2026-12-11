import os

os.environ.setdefault("LLM_PROVIDER", "mock")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")

from fastapi.testclient import TestClient

from services.generation.app import app


def _chunk(text: str, score: float = 0.9) -> dict:
    return {
        "id": "point-1",
        "text": text,
        "score": score,
        "doc_id": "doc-1",
        "title": "Motor Insurance Policy Wording",
        "page": 2,
        "section": "Section 2: Coverages",
        "source": "data/sample/motor_insurance_policy.md",
    }


def test_generate_with_context_returns_cited_answer():
    with TestClient(app) as client:
        response = client.post(
            "/generate",
            json={
                "query": "What is the third-party property damage limit?",
                "contexts": [_chunk(
                    "Third-party property damage is limited to PKR 2,000,000 per accident. "
                    "Bodily injury is covered under statutory law."
                )],
                "use_cache": False,
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["abstained"] is False
    assert body["answer"]
    assert body["citations"]
    assert body["citations"][0]["index"] == 1
    assert body["usage"]["total_tokens"] > 0


def test_generate_without_context_abstains():
    with TestClient(app) as client:
        response = client.post("/generate", json={"query": "Anything?", "contexts": [], "use_cache": False})
    assert response.status_code == 200
    body = response.json()
    assert body["abstained"] is True
    assert body["abstain_reason"] == "no_context"


def test_generate_low_relevance_abstains_without_llm():
    with TestClient(app) as client:
        response = client.post(
            "/generate",
            json={"query": "Anything?", "contexts": [_chunk("Unrelated text", score=0.01)], "use_cache": False},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["abstained"] is True
    assert body["abstain_reason"] == "low_relevance"


def test_ready_and_health():
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["provider"] == "mock"
