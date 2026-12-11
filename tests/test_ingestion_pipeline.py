import asyncio
from types import SimpleNamespace

from common.config import Settings

import services.ingestion.pipeline as pipeline_module
from services.ingestion.pipeline import IngestionPipeline


class FakeCache:
    def __init__(self):
        self.data = {}

    async def get_json(self, key):
        return self.data.get(key)

    async def set_json(self, key, value, ttl=None):
        self.data[key] = value
        return True


def _install_fakes(monkeypatch, captured, dim=4):
    async def fake_request_json(service, path, *, json=None, **kwargs):
        texts = (json or {}).get("texts", [])
        return {"vectors": [[0.1, 0.2, 0.3, 0.4][:dim] for _ in texts]}

    async def fake_find_by_sha(sha256, settings=None):
        return None

    async def fake_delete_by_doc(doc_id, settings=None):
        captured.setdefault("deleted", []).append(doc_id)

    async def fake_upsert(points, settings=None, batch=128):
        captured.setdefault("points", []).extend(points)
        return len(points)

    def fake_make_point(point_id, vector, payload):
        return SimpleNamespace(id=point_id, vector=vector, payload=payload)

    monkeypatch.setattr(pipeline_module, "_make_point", fake_make_point)
    monkeypatch.setattr(pipeline_module, "request_json", fake_request_json)
    monkeypatch.setattr(pipeline_module.store, "find_by_sha", fake_find_by_sha)
    monkeypatch.setattr(pipeline_module.store, "delete_by_doc", fake_delete_by_doc)
    monkeypatch.setattr(pipeline_module.store, "upsert_points", fake_upsert)


def test_pipeline_indexes_deduplicates_and_versions(monkeypatch, tmp_path):
    captured = {}
    _install_fakes(monkeypatch, captured)
    settings = Settings(embedding_dim=4, chunk_size=64, chunk_overlap=8, ingest_parse_extensions=".txt,.md")
    cache = FakeCache()
    pipeline = IngestionPipeline(settings, cache)

    document = tmp_path / "motor.txt"
    document.write_text(
        "MOTOR POLICY\n\nSection 1: Coverages\n" + "Flood and theft are covered by this policy. " * 80,
        encoding="utf-8",
    )

    first = asyncio.run(pipeline.ingest_file(str(document)))
    assert first.status == "indexed"
    assert first.chunks > 0
    assert captured["points"], "vectors should be upserted"
    payload = captured["points"][0].payload
    assert payload["doc_id"] == first.doc_id
    assert payload["sha256"]
    assert payload["section"]

    second = asyncio.run(pipeline.ingest_file(str(document)))
    assert second.status == "skipped"
    assert second.reason == "duplicate_sha256"

    document.write_text(
        "MOTOR POLICY\n\nSection 1: Coverages\n" + "Fire and third-party liability are covered. " * 80,
        encoding="utf-8",
    )
    third = asyncio.run(pipeline.ingest_file(str(document)))
    assert third.status == "indexed"
    assert third.reason == "updated"
    assert first.doc_id in captured["deleted"]


def test_pipeline_rejects_invalid_document(monkeypatch, tmp_path):
    captured = {}
    _install_fakes(monkeypatch, captured)
    settings = Settings(embedding_dim=4, chunk_size=64, chunk_overlap=8, ingest_parse_extensions=".txt")
    pipeline = IngestionPipeline(settings, FakeCache())

    bad = tmp_path / "malware.exe"
    bad.write_bytes(b"MZ not a policy")
    result = asyncio.run(pipeline.ingest_file(str(bad)))
    assert result.status == "failed"
    assert "unsupported extension" in result.error
