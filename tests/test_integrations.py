"""Checks for the real Gemini request builder and the cache fallback.

These tests do not use a network or an API key.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.cache import CacheService, make_cache_key
from app.tutor import GeminiTutor, TutorNotConfiguredError, TutorUpstreamError


class FakeModels:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls: list[dict] = []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


def tutor_with_fake_client(models: FakeModels):
    tutor = GeminiTutor(api_key="test-key", model="gemini-test")
    tutor._client = SimpleNamespace(aio=SimpleNamespace(models=models))
    return tutor


def test_gemini_tutor_builds_contents_and_system_instruction():
    models = FakeModels(response=SimpleNamespace(text="  Here is a clear answer.  "))
    tutor = tutor_with_fake_client(models)
    history = [
        {"role": "assistant", "content": "A dangling model turn that should be skipped."},
        {"role": "user", "content": "What is a fraction?"},
        {"role": "assistant", "content": "A fraction shows equal parts of a whole."},
    ]

    answer = asyncio.run(tutor.answer("Give me an example.", history))

    assert answer == "Here is a clear answer."
    assert len(models.calls) == 1
    call = models.calls[0]
    assert call["model"] == "gemini-test"
    assert call["config"].system_instruction

    roles = [content.role for content in call["contents"]]
    texts = [content.parts[0].text for content in call["contents"]]
    assert roles == ["user", "model", "user"]
    assert texts == [
        "What is a fraction?",
        "A fraction shows equal parts of a whole.",
        "Give me an example.",
    ]


def test_gemini_tutor_missing_key_and_upstream_errors():
    missing = GeminiTutor(api_key="", model="gemini-test")
    with pytest.raises(TutorNotConfiguredError) as exc_info:
        asyncio.run(missing.answer("Hello", []))
    assert "GEMINI_API_KEY" in str(exc_info.value)

    empty = tutor_with_fake_client(FakeModels(response=SimpleNamespace(text="  ")))
    with pytest.raises(TutorUpstreamError) as exc_info:
        asyncio.run(empty.answer("Hello", []))
    assert "empty answer" in str(exc_info.value)

    auth_error = RuntimeError("bad key")
    auth_error.code = 403
    denied = tutor_with_fake_client(FakeModels(error=auth_error))
    with pytest.raises(TutorUpstreamError) as exc_info:
        asyncio.run(denied.answer("Hello", []))
    assert "GEMINI_API_KEY" in str(exc_info.value)

    model_error = RuntimeError("missing model")
    model_error.code = 404
    wrong_model = tutor_with_fake_client(FakeModels(error=model_error))
    with pytest.raises(TutorUpstreamError) as exc_info:
        asyncio.run(wrong_model.answer("Hello", []))
    assert "GEMINI_MODEL" in str(exc_info.value)


def test_cache_key_normalizes_question_and_tracks_context():
    base = make_cache_key("What is 2 + 2?", [], "gemini-test")
    spaced = make_cache_key("  what is   2 + 2?  ", [], "gemini-test")
    other_model = make_cache_key("What is 2 + 2?", [], "another-model")
    with_context = make_cache_key(
        "Why?",
        [
            {"role": "user", "content": "What is 2 + 2?"},
            {"role": "assistant", "content": "4"},
        ],
        "gemini-test",
    )
    assert base == spaced
    assert base != other_model
    assert base.startswith("tutor:answer:")
    assert len(base) == len("tutor:answer:") + 64
    assert with_context != make_cache_key("Why?", [], "gemini-test")


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def ping(self):
        return True

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value

    async def aclose(self):
        return None


def test_cache_uses_redis_when_available_and_expires_memory_entries(monkeypatch):
    async def scenario():
        cache = CacheService("redis://example.invalid/0")
        fake = FakeRedis()
        cache._redis = fake
        cache._backend = "redis"

        assert cache.backend == "redis"
        assert await cache.get("missing") is None
        await cache.set("answer", "from redis", 60)
        assert fake.store == {"answer": "from redis"}
        assert await cache.get("answer") == "from redis"

        async def broken_get(key):
            raise ConnectionError("redis went away")

        fake.get = broken_get
        assert await cache.get("answer") is None
        assert cache.backend == "memory"

        # The fallback now stores the value in memory.
        await cache.set("answer", "from memory", 60)
        assert await cache.get("answer") == "from memory"

        # A zero or negative TTL must not store anything.
        await cache.set("short", "nope", 0)
        assert await cache.get("short") is None

        await cache.close()

    asyncio.run(scenario())


def test_cache_connect_falls_back_when_redis_is_unreachable():
    async def scenario():
        cache = CacheService("redis://127.0.0.1:6399/0")
        await cache.connect()
        assert cache.backend == "memory"
        await cache.set("key", "value", 60)
        assert await cache.get("key") == "value"

        empty_url = CacheService("")
        await empty_url.connect()
        assert empty_url.backend == "memory"

    asyncio.run(scenario())
