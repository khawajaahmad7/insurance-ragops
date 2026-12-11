import os

os.environ.setdefault("LLM_PROVIDER", "mock")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")

from fastapi.testclient import TestClient

from services.gateway import app as gateway_module


class _FakeCache:
    def __init__(self, hit: dict):
        self.hit = hit

    async def get_json(self, _key: str):
        return self.hit

    async def set_json(self, *_args, **_kwargs):
        return True

    async def close(self):
        return None


def test_cached_response_uses_current_question(monkeypatch):
    hit = {
        "request_id": "old",
        "question": "ravel",
        "answer": "Travel policy summary.",
        "abstained": False,
        "retrieved": 10,
        "timings": {"total_ms": 1.0},
    }
    monkeypatch.setattr(gateway_module, "get_cache", lambda: _FakeCache(hit))

    with TestClient(gateway_module.app) as client:
        response = client.post("/query", json={"question": "travel"})

    assert response.status_code == 200
    body = response.json()
    assert body["cached"] is True
    assert body["question"] == "travel"
    assert body["answer"] == "Travel policy summary."
