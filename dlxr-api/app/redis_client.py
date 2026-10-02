"""Shared asyncio Redis client (SSO codes)."""

import redis.asyncio as redis

from app.config import get_settings

_client: redis.Redis | None = None


def redis_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.from_url(get_settings().redis_url, decode_responses=True)
    return _client


async def close_redis() -> None:
    if _client is not None:
        await _client.aclose()
