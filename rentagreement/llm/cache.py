"""Provider-independent response cache: Redis, or an in-process LRU when Redis is unavailable."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict
from typing import Any, Protocol

log = logging.getLogger(__name__)


def cache_key(task: str, prompt_version: str, payload: dict[str, Any]) -> str:
    """Provider-independent key: an answer from GPT can later be served to an Ollama request."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(f"{task}|{prompt_version}|{canonical}".encode()).hexdigest()
    return f"llm:{task}:{prompt_version}:{digest}"


class LLMCache(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...
    def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None: ...


class MemoryCache:
    """Bounded LRU for tests and Redis outages. Entries do not expire (`ttl_s` is ignored)."""

    def __init__(self, max_items: int = 5_000) -> None:
        self._data: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max = max_items
        self._lock = threading.Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]
        return None

    def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)


class RedisCache:
    def __init__(self, url: str) -> None:
        import redis

        self._client = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            raw = self._client.get(key)
            value = json.loads(raw) if raw else None
        except Exception as exc:  # cache must never break drafting
            log.warning("redis get failed", extra={"error": str(exc)})
            return None
        return value if isinstance(value, dict) else None

    def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        try:
            self._client.set(key, json.dumps(value, ensure_ascii=False), ex=ttl_s)
        except Exception as exc:
            log.warning("redis set failed", extra={"error": str(exc)})


def build_cache(redis_url: str | None) -> LLMCache:
    if redis_url:
        try:
            cache = RedisCache(redis_url)
            cache._client.ping()
            return cache
        except Exception as exc:
            log.warning("redis unavailable, using in-process cache", extra={"error": str(exc)})
    return MemoryCache()
