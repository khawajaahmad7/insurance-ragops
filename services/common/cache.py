"""Async Redis helpers: caches, the ingestion queue and job bookkeeping."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import redis.asyncio as aioredis

from . import logging as ragops_logging
from .config import get_settings

logger = ragops_logging.get_logger("cache")


class RedisCache:
    def __init__(self, url: str):
        self._redis = aioredis.from_url(
            url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=5,
            health_check_interval=30,
        )

    async def close(self) -> None:
        try:
            await self._redis.aclose()
        except Exception:  # noqa: BLE001
            pass
        get_cache.cache_clear()

    async def ping(self) -> bool:
        try:
            return bool(await self._redis.ping())
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_ping_failed", error=str(exc))
            return False

    async def get_json(self, key: str) -> Any | None:
        try:
            raw = await self._redis.get(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_get_failed", key=key, error=str(exc))
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> bool:
        try:
            payload = json.dumps(value, separators=(",", ":"), default=str)
            if ttl:
                await self._redis.set(key, payload, ex=ttl)
            else:
                await self._redis.set(key, payload)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_set_failed", key=key, error=str(exc))
            return False

    async def delete(self, *keys: str) -> None:
        try:
            if keys:
                await self._redis.delete(*keys)
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_delete_failed", error=str(exc))

    async def incr(self, key: str) -> int | None:
        try:
            return int(await self._redis.incr(key))
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_incr_failed", key=key, error=str(exc))
            return None

    async def hset_json(self, key: str, mapping: dict[str, Any], ttl: int | None = None) -> None:
        try:
            flat = {k: json.dumps(v, default=str) for k, v in mapping.items()}
            await self._redis.hset(key, mapping=flat)
            if ttl:
                await self._redis.expire(key, ttl)
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_hset_failed", key=key, error=str(exc))

    async def hgetall(self, key: str) -> dict[str, Any]:
        try:
            raw = await self._redis.hgetall(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_hgetall_failed", key=key, error=str(exc))
            return {}
        decoded: dict[str, Any] = {}
        for field, value in raw.items():
            try:
                decoded[field] = json.loads(value)
            except (TypeError, ValueError):
                decoded[field] = value
        return decoded

    async def lpush_json(self, key: str, value: Any) -> None:
        await self._redis.lpush(key, json.dumps(value, default=str))

    async def brpop_json(self, key: str, timeout: int = 5) -> Any | None:
        try:
            result = await self._redis.brpop(key, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis_brpop_failed", key=key, error=str(exc))
            return None
        if not result:
            return None
        _, raw = result
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    async def llen(self, key: str) -> int:
        try:
            return int(await self._redis.llen(key))
        except Exception:  # noqa: BLE001
            return 0

    async def keys(self, pattern: str) -> list[str]:
        try:
            return [k async for k in self._redis.scan_iter(match=pattern, count=200)]
        except Exception:  # noqa: BLE001
            return []


@lru_cache
def get_cache() -> RedisCache:
    return RedisCache(get_settings().redis_url)
