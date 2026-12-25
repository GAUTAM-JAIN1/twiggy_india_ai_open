"""Unit tests for Groq-only multi-key round-robin rotation and 429 cooldown failover."""

from __future__ import annotations

import asyncio
import json

import openai

if int(openai.__version__.split(".")[0]) >= 3:
    import httpx2 as httpx
else:
    import httpx

import pytest
from app.config import Settings, get_settings
from app.services import llm


def _sse_ok(text: str = "Hello") -> httpx.Response:
    chunk = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "openai/gpt-oss-20b",
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)


@pytest.fixture(autouse=True)
def _clean_groq_state(monkeypatch):
    llm.reset_groq_key_state()
    cfg = get_settings()
    monkeypatch.setattr(cfg, "llm_provider", "groq")
    monkeypatch.setattr(cfg, "llm_model", "")
    monkeypatch.setattr(cfg, "groq_api_key", "")
    monkeypatch.setattr(cfg, "groq_api_keys", "")
    yield
    llm.reset_groq_key_state()


def test_groq_api_key_list_precedence_dedup_and_fallback():
    fallback = Settings(
        _env_file=None,
        groq_api_key=" single-key ",
        groq_api_keys="",
    )
    assert fallback.groq_api_key_list() == ["single-key"]

    multi = Settings(
        _env_file=None,
        groq_api_key="legacy-key",
        groq_api_keys=" key-1 , key-2, key-1 , , key-3 ",
    )
    assert multi.groq_api_key_list() == ["key-1", "key-2", "key-3"]
    assert "key-1" not in repr(multi)


async def test_groq_round_robin_spreads_across_keys(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_keys", "gsk_one, gsk_two, gsk_three")
    seen_auth: list[str] = []

    async def send(self, request):
        assert request.url.host == "api.groq.com"
        seen_auth.append(request.headers.get("authorization", ""))
        return _sse_ok("ok")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    client, model = llm.connect()
    async with client:
        for _ in range(4):
            parts = [
                part
                async for part in llm.completion(
                    client, model, [{"role": "user", "content": "hi"}], ["view_cart"]
                )
            ]
            assert parts == ["ok"]

    assert seen_auth == [
        "Bearer gsk_one",
        "Bearer gsk_two",
        "Bearer gsk_three",
        "Bearer gsk_one",
    ]


async def test_groq_429_rotates_immediately_without_sleep(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_keys", "gsk_k1,gsk_k2,gsk_k3")
    seen_auth: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def send(self, request):
        assert request.url.host == "api.groq.com"
        auth = request.headers.get("authorization", "")
        seen_auth.append(auth)
        if auth == "Bearer gsk_k1":
            return httpx.Response(
                429,
                headers={"Retry-After": "120"},
                json={"error": {"message": "Rate limit reached"}},
            )
        return _sse_ok("recovered")

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    records: list[dict] = []
    token = llm.usage_log.set(records)
    try:
        client, model = llm.connect()
        async with client:
            parts = [
                part
                async for part in llm.completion(
                    client, model, [{"role": "user", "content": "hi"}], ["view_cart"]
                )
            ]
            assert parts == ["recovered"]
            # Subsequent request must skip cooled gsk_k1 and continue round-robin.
            parts2 = [
                part
                async for part in llm.completion(
                    client, model, [{"role": "user", "content": "again"}], ["view_cart"]
                )
            ]
            assert parts2 == ["recovered"]
    finally:
        llm.usage_log.reset(token)

    assert seen_auth == ["Bearer gsk_k1", "Bearer gsk_k2", "Bearer gsk_k3"]
    assert sleeps == []
    assert records[0]["rate_limit_retries"] == 1


async def test_groq_429_default_cooldown_when_retry_after_missing(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_keys", "gsk_a,gsk_b")
    seen_auth: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def send(self, request):
        assert request.url.host == "api.groq.com"
        auth = request.headers.get("authorization", "")
        seen_auth.append(auth)
        if auth == "Bearer gsk_a":
            return httpx.Response(429, json={"error": {"message": "TPM exceeded"}})
        return _sse_ok("ok-b")

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    client, model = llm.connect()
    async with client:
        for _ in range(2):
            parts = [
                part
                async for part in llm.completion(
                    client, model, [{"role": "user", "content": "hi"}], ["view_cart"]
                )
            ]
            assert parts == ["ok-b"]

    assert seen_auth == ["Bearer gsk_a", "Bearer gsk_b", "Bearer gsk_b"]
    assert sleeps == []


async def test_groq_backward_compatible_single_key(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_key", "gsk_legacy_only")
    monkeypatch.setattr(cfg, "groq_api_keys", "")
    seen_auth: list[str] = []

    async def send(self, request):
        assert request.url.host == "api.groq.com"
        seen_auth.append(request.headers.get("authorization", ""))
        return _sse_ok("legacy-ok")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    client, model = llm.connect()
    async with client:
        parts = [
            part
            async for part in llm.completion(
                client, model, [{"role": "user", "content": "hi"}], ["view_cart"]
            )
        ]
    assert parts == ["legacy-ok"]
    assert seen_auth == ["Bearer gsk_legacy_only"]


async def test_groq_all_keys_cooled_long_raises_without_sleeping(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_keys", "gsk_x,gsk_y")
    seen_auth: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def send(self, request):
        assert request.url.host == "api.groq.com"
        seen_auth.append(request.headers.get("authorization", ""))
        return httpx.Response(
            429,
            headers={"Retry-After": "90"},
            json={"error": {"message": "Quota exhausted"}},
        )

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    client, model = llm.connect()
    async with client:
        with pytest.raises(llm.ModelUnavailable, match="quota exhausted .*429"):
            await anext(
                llm.completion(client, model, [{"role": "user", "content": "hi"}], ["view_cart"])
            )
        # Second attempt fails immediately without hitting HTTP or sleeping.
        with pytest.raises(llm.ModelUnavailable, match="quota exhausted .*429"):
            await anext(
                llm.completion(client, model, [{"role": "user", "content": "hi"}], ["view_cart"])
            )

    assert seen_auth == ["Bearer gsk_x", "Bearer gsk_y"]
    assert sleeps == []


async def test_groq_all_keys_cooled_short_sleeps_once_then_retries(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_keys", "gsk_s1,gsk_s2")
    calls = 0
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        # Simulate cooldown expiry so retry can pick a healthy key immediately.
        llm._retry_at.clear()

    async def send(self, request):
        nonlocal calls
        assert request.url.host == "api.groq.com"
        calls += 1
        if calls <= 2:
            return httpx.Response(
                429,
                headers={"Retry-After": "3"},
                json={"error": {"message": "Short burst limit"}},
            )
        return _sse_ok("after-wait")

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    client, model = llm.connect()
    async with client:
        parts = [
            part
            async for part in llm.completion(
                client, model, [{"role": "user", "content": "hi"}], ["view_cart"]
            )
        ]

    assert parts == ["after-wait"]
    assert calls == 3
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 3.0
