"""Thin, lazily-imported wrapper around the async Qdrant client."""

from __future__ import annotations

from typing import Any

from . import logging as ragops_logging
from .config import Settings, get_settings

logger = ragops_logging.get_logger("qdrant")

_CLIENT = None


def get_client(settings: Settings | None = None):
    global _CLIENT
    if _CLIENT is None:
        from qdrant_client import AsyncQdrantClient

        settings = settings or get_settings()
        _CLIENT = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=30,
        )
    return _CLIENT


async def close_client() -> None:
    global _CLIENT
    if _CLIENT is not None:
        try:
            await _CLIENT.close()
        except Exception:  # noqa: BLE001
            pass
    _CLIENT = None


def _filter(filters: dict[str, Any] | None):
    if not filters:
        return None
    from qdrant_client.http import models as qm

    must = []
    for key, value in filters.items():
        if isinstance(value, (list, tuple, set)):
            must.append(qm.FieldCondition(key=key, match=qm.MatchAny(any=list(value))))
        else:
            must.append(qm.FieldCondition(key=key, match=qm.MatchValue(value=value)))
    return qm.Filter(must=must)


async def ensure_collection(settings: Settings | None = None) -> bool:
    from qdrant_client.http import models as qm

    settings = settings or get_settings()
    client = get_client(settings)
    name = settings.qdrant_collection
    collections = await client.get_collections()
    if name in {c.name for c in collections.collections}:
        return False

    kwargs: dict[str, Any] = {
        "collection_name": name,
        "vectors_config": qm.VectorParams(
            size=settings.embedding_dim,
            distance=qm.Distance.COSINE,
        ),
    }
    if settings.qdrant_cluster_enabled:
        kwargs["shard_number"] = settings.qdrant_shard_number
        kwargs["replication_factor"] = settings.qdrant_replication_factor
    await client.create_collection(**kwargs)

    for field in ("doc_id", "source", "sha256", "title"):
        try:
            await client.create_payload_index(
                collection_name=name,
                field_name=field,
                field_schema=qm.PayloadSchemaType.KEYWORD,
            )
        except Exception as exc:  # noqa: BLE001 - index may already exist
            logger.debug("payload_index_exists", field=field, error=str(exc))
    logger.info("collection_created", collection=name)
    return True


async def upsert_points(points: list[Any], settings: Settings | None = None, batch: int = 128) -> int:
    settings = settings or get_settings()
    client = get_client(settings)
    total = 0
    for start in range(0, len(points), batch):
        chunk = points[start : start + batch]
        await client.upsert(collection_name=settings.qdrant_collection, points=chunk, wait=True)
        total += len(chunk)
    return total


async def search(
    vector: list[float],
    limit: int,
    filters: dict[str, Any] | None = None,
    score_threshold: float | None = None,
    settings: Settings | None = None,
):
    settings = settings or get_settings()
    client = get_client(settings)
    result = await client.query_points(
        collection_name=settings.qdrant_collection,
        query=vector,
        limit=limit,
        query_filter=_filter(filters),
        score_threshold=score_threshold,
        with_payload=True,
        with_vectors=False,
    )
    return result.points


async def count(settings: Settings | None = None) -> int:
    settings = settings or get_settings()
    client = get_client(settings)
    result = await client.count(collection_name=settings.qdrant_collection, exact=True)
    return int(result.count)


async def delete_by_doc(doc_id: str, settings: Settings | None = None) -> None:
    from qdrant_client.http import models as qm

    settings = settings or get_settings()
    client = get_client(settings)
    await client.delete(
        collection_name=settings.qdrant_collection,
        points_selector=qm.FilterSelector(filter=_filter({"doc_id": doc_id})),
        wait=True,
    )


async def find_by_sha(sha256: str, settings: Settings | None = None) -> dict[str, Any] | None:
    settings = settings or get_settings()
    client = get_client(settings)
    records, _ = await client.scroll(
        collection_name=settings.qdrant_collection,
        scroll_filter=_filter({"sha256": sha256}),
        limit=1,
        with_payload=True,
        with_vectors=False,
    )
    if not records:
        return None
    return dict(records[0].payload or {})


async def ping(settings: Settings | None = None) -> bool:
    try:
        client = get_client(settings)
        await client.get_collections()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("qdrant_ping_failed", error=str(exc))
        return False
