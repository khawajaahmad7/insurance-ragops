import asyncio

from common.http import _TargetPool
from common.middleware import normalize_path


def test_normalize_path_limits_cardinality():
    assert normalize_path("/jobs/abc123def4567890") == "/jobs/{id}"
    assert normalize_path("/jobs/12345") == "/jobs/{id}"
    assert normalize_path("/health") == "/health"


def test_target_pool_round_robins(monkeypatch):
    async def fake_resolve(self):
        return ["http://10.0.0.1:8002", "http://10.0.0.2:8002"]

    monkeypatch.setattr(_TargetPool, "_resolve", fake_resolve)
    pool = _TargetPool("retrieval", 8002)

    async def scenario():
        first = await pool.ordered_targets()
        second = await pool.ordered_targets()
        return first, second

    first, second = asyncio.run(scenario())
    assert set(first) == {"http://10.0.0.1:8002", "http://10.0.0.2:8002"}
    assert first != second, "consecutive calls should start at different replicas"


def test_failed_target_is_ejected(monkeypatch):
    async def fake_resolve(self):
        return ["http://10.0.0.1:8002", "http://10.0.0.2:8002"]

    monkeypatch.setattr(_TargetPool, "_resolve", fake_resolve)
    pool = _TargetPool("retrieval", 8002, cooldown_s=60)

    async def scenario():
        pool.mark_failure("http://10.0.0.1:8002")
        return await pool.ordered_targets()

    healthy = asyncio.run(scenario())
    assert healthy == ["http://10.0.0.2:8002"]
