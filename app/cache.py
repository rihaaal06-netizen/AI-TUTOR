"""Redis answer cache with an in-memory fallback when Redis is unavailable."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

logger = logging.getLogger("sage_tutor.cache")


def make_cache_key(question: str, history: list[dict[str, Any]], model: str) -> str:
    """Build a key from the model, normalized question, and conversation context."""
    normalized_question = " ".join(question.casefold().split())
    context = [[message["role"], message["content"]] for message in history]
    payload = json.dumps(
        {"model": model, "question": normalized_question, "context": context},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"tutor:answer:{digest}"


class CacheService:
    def __init__(self, redis_url: str, memory_max_items: int = 1000) -> None:
        self._redis_url = redis_url
        self._redis: Any | None = None
        self._memory: dict[str, tuple[float, str]] = {}
        self._memory_max_items = memory_max_items
        self._backend = "memory"

    @property
    def backend(self) -> str:
        return self._backend

    async def connect(self) -> None:
        if not self._redis_url:
            logger.info("REDIS_URL is empty. Using in-memory cache.")
            return

        try:
            from redis.asyncio import Redis
        except ImportError:
            logger.warning("redis package is not installed. Using in-memory cache.")
            return

        client = None
        try:
            client = Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
            await client.ping()
        except Exception as exc:
            logger.warning(
                "Redis is not reachable (%s). Using in-memory cache fallback.",
                type(exc).__name__,
            )
            if client is not None:
                await self._close_client(client)
            return

        self._redis = client
        self._backend = "redis"
        logger.info("Connected to Redis cache.")

    async def get(self, key: str) -> str | None:
        if self._redis is not None:
            try:
                value = await self._redis.get(key)
                return value if isinstance(value, str) else None
            except Exception as exc:
                await self._disable_redis(exc)
                return None

        entry = self._memory.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            self._memory.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return

        if self._redis is not None:
            try:
                await self._redis.set(key, value, ex=ttl_seconds)
                return
            except Exception as exc:
                await self._disable_redis(exc)

        self._purge_memory()
        if key not in self._memory and len(self._memory) >= self._memory_max_items:
            oldest_key = next(iter(self._memory))
            self._memory.pop(oldest_key, None)
        self._memory[key] = (time.monotonic() + ttl_seconds, value)

    async def close(self) -> None:
        if self._redis is not None:
            await self._close_client(self._redis)
            self._redis = None
            self._backend = "memory"

    def clear_memory(self) -> None:
        self._memory.clear()

    def _purge_memory(self) -> None:
        now = time.monotonic()
        expired = [key for key, (expires_at, _) in self._memory.items() if expires_at <= now]
        for key in expired:
            self._memory.pop(key, None)

    async def _disable_redis(self, exc: Exception) -> None:
        logger.warning(
            "Redis operation failed (%s). Switching to in-memory cache.",
            type(exc).__name__,
        )
        client = self._redis
        self._redis = None
        self._backend = "memory"
        if client is not None:
            await self._close_client(client)

    @staticmethod
    async def _close_client(client: Any) -> None:
        try:
            await client.aclose()
        except Exception:
            pass
