import base64
import json
import os

import httpx
import pytest
import requests
from app.config import get_settings
from app.services import voice_service as voice


@pytest.fixture
async def headers(client, monkeypatch):
    # Never spend credits when a developer has a real key configured.
    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "")
    monkeypatch.setattr(get_settings(), "groq_api_key", "")
    monkeypatch.setattr(voice, "_elevenlabs_cooldown_until", 0.0)
    result = await client.post("/api/eval/token", json={"city": "Mumbai", "diet": "veg", "budget": 500})
    return {"Authorization": "Bearer " + result.json()["token"]}


async def test_protected_endpoints(client):
    for path, args in [
        ("chat/stream", {"json": {"message": "yes"}}),
        ("voice/stt", {"files": {"audio": ("test.webm", b"audio", "audio/webm")}}),
        ("voice/tts", {"json": {"text": "hello"}}),
    ]:
        assert (await client.post("/api/" + path, **args)).status_code == 401


async def test_deepgram_fallback(client, headers, monkeypatch):
    calls = []

    async def send(self, request):
        assert request.headers["authorization"] == "Token test"
        assert request.content == b"speech"
        assert request.headers["content-type"] == "audio/webm"
        calls.append(request.url.params)
        if len(calls) == 1:
            return httpx.Response(502)
        return httpx.Response(
            200,
            json={
                "results": {
                    "channels": [
                        {"alternatives": [{"transcript": "Bhai paneer mangwa de"}]},
                    ]
                }
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(get_settings(), "deepgram_api_key", "test")
    monkeypatch.setattr(get_settings(), "deepgram_keyterms", "Paneer, Dosa")
    r = await client.post(
        "/api/voice/stt",
        headers=headers,
        files={"audio": ("utterance.webm", b"speech", "audio/webm;codecs=opus")},
    )
    assert r.json()["transcript"] == "Bhai paneer mangwa de" and r.json()["latency_ms"] >= 0
    assert [c["model"] for c in calls] == ["nova-3", "nova-2"]
    keyterms = calls[0].get_list("keyterm")
    assert keyterms[:2] == ["Paneer", "Dosa"] and "Jain" in keyterms and len(keyterms) <= 50
    assert "keyterm" not in calls[1]
    assert all(c["language"] == "multi" and c["smart_format"] == "true" for c in calls)


async def test_elevenlabs_primary(client, headers, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(cfg, "elevenlabs_voice_id", "test-voice")
    monkeypatch.setattr(cfg, "elevenlabs_model_id", "eleven_flash_v2_5")

    async def send(self, request):
        assert request.method == "POST"
        assert (
            str(request.url)
            == "https://api.elevenlabs.io/v1/text-to-speech/test-voice?output_format=mp3_44100_64"
        )
        assert request.headers["xi-api-key"] == "test-key"
        assert set(request.extensions["timeout"].values()) == {8.0}
        assert json.loads(request.content) == {
            "text": "Namaste",
            "model_id": "eleven_flash_v2_5",
            "voice_settings": {
                "stability": 0.45,
                "similarity_boost": 0.78,
                "style": 0.15,
                "use_speaker_boost": True,
            },
        }
        return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=b"ID3primary")

    async def unexpected_edge(text):
        pytest.fail("Edge must not be called after successful synthesis")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(voice, "_edge_audio", unexpected_edge)
    r = await client.post("/api/voice/tts", headers=headers, json={"text": "Namaste"})
    assert r.status_code == 200 and r.content == b"ID3primary"
    assert r.headers["content-type"] == "audio/mpeg"
    assert r.headers["X-TTS-Provider"] == "elevenlabs"


@pytest.mark.parametrize("failure", [401, 402, 429, 502, "timeout", "empty", "json"])
async def test_elevenlabs_falls_back_to_edge(client, headers, monkeypatch, caplog, failure):
    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "elevenlabs_voice_id", "test-voice")
    calls = []

    async def send(self, request):
        calls.append("elevenlabs")
        if failure == "timeout":
            raise httpx.ReadTimeout("test timeout")
        if failure == "empty":
            return httpx.Response(200, content=b"")
        if failure == "json":
            return httpx.Response(200, json={"error": "invalid response"})
        return httpx.Response(failure, content=b"upstream failure")

    async def edge(text):
        calls.append("edge")
        return b"ID3edge"

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(voice, "_edge_audio", edge)
    with caplog.at_level("WARNING", logger=voice.logger.name):
        r = await client.post("/api/voice/tts", headers=headers, json={"text": "Namaste"})
    assert calls == ["elevenlabs", "edge"]
    assert any(rec.levelname == "WARNING" and "ElevenLabs" in rec.message for rec in caplog.records)
    assert r.status_code == 200 and r.content == b"ID3edge"
    assert r.headers["content-type"] == "audio/mpeg"
    assert r.headers["X-TTS-Provider"] == "edge-tts"


async def test_edge_stream(client, headers, monkeypatch):
    async def stream(self):
        yield {"type": "WordBoundary"}
        yield {"type": "audio", "data": b"abc"}
        yield {"type": "audio", "data": b"def"}

    monkeypatch.setattr(voice.edge_tts.Communicate, "stream", stream)
    r = await client.post("/api/voice/tts", headers=headers, json={"text": "Namaste"})
    assert r.headers["content-type"] == "audio/mpeg" and r.content == b"abcdef"
    assert r.headers["X-TTS-Provider"] == "edge-tts"


@pytest.mark.parametrize("failure", [TimeoutError(), RuntimeError("502 Bad Gateway")])
async def test_fallback_real_gtts_client(client, headers, monkeypatch, failure):
    async def unavailable(self, request):
        return httpx.Response(429)

    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "elevenlabs_voice_id", "test-voice")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unavailable)

    async def stream(self):
        yield {"type": "audio", "data": b"discard partial audio"}
        raise failure

    monkeypatch.setattr(voice.edge_tts.Communicate, "stream", stream)
    sent = []

    def send(self, request, **kwargs):
        sent.append(request)
        resp = requests.Response()
        resp.request = request
        resp.status_code = 200
        data = base64.b64encode(b"mp3 audio").decode()
        resp._content = ('[["wrb.fr","jQ1olc","[\\"' + data + '\\"]"]]').encode()
        resp._content_consumed = True
        return resp

    live = os.getenv("LIVE_GTTS") == "1"
    if not live:
        monkeypatch.setattr(requests.Session, "send", send)
    r = await client.post("/api/voice/tts", headers=headers, json={"text": "Namaste"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert r.headers["X-TTS-Provider"] == "gtts"
    if live:
        assert len(r.content) > 1000 and r.content.startswith((b"ID3", b"\xff"))
    else:
        assert r.content == b"mp3 audio"
        assert sent[0].url.startswith("https://translate.google.co.in/")


def test_sanitize_for_speech():
    text = "# Menu 🍛\n- **Biryani** ***₹339***\n- _Extra_ `raita` ₹20"
    assert voice.sanitize_for_speech(text) == "Menu Biryani 339 rupees Extra raita 20 rupees"


async def test_key_without_voice_uses_clean_edge_input(client, headers, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "elevenlabs_voice_id", " ")

    async def unexpected(text):
        pytest.fail("A key alone must not enable ElevenLabs")

    async def edge(text):
        assert text == "Total 339 rupees"
        return b"audio"

    monkeypatch.setattr(voice, "_elevenlabs_audio", unexpected)
    monkeypatch.setattr(voice, "_edge_audio", edge)
    with caplog.at_level("WARNING", logger=voice.logger.name):
        assert await voice.synthesize_with_provider("***Total*** ₹339") == (b"audio", "edge-tts")
    assert any(rec.levelname == "WARNING" and "skipped" in rec.message for rec in caplog.records)


async def test_deepgram_primary_over_whisper(client, headers, monkeypatch):
    hosts = []

    async def send(self, request):
        hosts.append(request.url.host)
        assert request.url.host == "api.deepgram.com"
        return httpx.Response(
            200,
            json={"results": {"channels": [{"alternatives": [{"transcript": "Masala dosa lao"}]}]}},
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(get_settings(), "deepgram_api_key", "dg-test")
    monkeypatch.setattr(get_settings(), "groq_api_key", "groq-test")
    assert await voice.transcribe(b"speech", "audio/webm") == "Masala dosa lao"
    assert hosts == ["api.deepgram.com"]


async def test_whisper_fallback_and_filters(client, headers, monkeypatch):
    calls = []
    replies = [
        {"text": "Bhai paneer mangwa de", "language": "hindi", "segments": []},
        {"text": "Order butter naan", "language": "english", "segments": []},
        {"text": "ایک مسالہ دوسہ", "language": "urdu", "segments": []},
        {"text": "Thank you.", "language": "english", "segments": []},
        {"text": "Merhaba dunya", "language": "turkish", "segments": []},
        {"text": "Altyazı M.K.", "language": "english", "segments": []},
    ]

    async def send(self, request):
        calls.append(request.url.host)
        if request.url.host == "api.deepgram.com":
            return httpx.Response(502)
        assert request.url.host == "api.groq.com"
        return httpx.Response(200, json=replies.pop(0))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(get_settings(), "deepgram_api_key", "dg-test")
    monkeypatch.setattr(get_settings(), "groq_api_key", "groq-test")
    assert await voice.transcribe(b"speech", "audio/webm") == "Bhai paneer mangwa de"
    assert calls == ["api.deepgram.com", "api.deepgram.com", "api.groq.com"]

    monkeypatch.setattr(get_settings(), "deepgram_api_key", "")
    assert await voice.transcribe(b"speech", "audio/webm") == "Order butter naan"
    assert await voice.transcribe(b"speech", "audio/webm") == "ایک مسالہ دوسہ"
    assert await voice.transcribe(b"noise", "audio/webm") == ""
    assert await voice.transcribe(b"foreign", "audio/webm") == ""
    assert await voice.transcribe(b"spam", "audio/webm") == ""


@pytest.mark.parametrize("status", [401, 402, 429])
async def test_elevenlabs_cooldown_logs_status_and_skips_retries(client, headers, monkeypatch, caplog, status):
    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "elevenlabs_voice_id", "test-voice")
    attempts = []

    async def send(self, request):
        attempts.append("elevenlabs")
        return httpx.Response(status, content=b'{"detail":"quota exceeded"}')

    async def edge(text):
        return b"ID3edge"

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(voice, "_edge_audio", edge)
    with caplog.at_level("WARNING", logger=voice.logger.name):
        assert await voice.synthesize_with_provider("First line") == (b"ID3edge", "edge-tts")
        assert await voice.synthesize_with_provider("Second line") == (b"ID3edge", "edge-tts")

    assert attempts == ["elevenlabs"]
    messages = [rec.message for rec in caplog.records if rec.levelname == "WARNING"]
    assert any(f"HTTP {status}" in msg and "quota exceeded" in msg for msg in messages)
    assert any("cooldown" in msg for msg in messages)

    monkeypatch.setattr(voice, "_elevenlabs_cooldown_until", 0.0)
    assert await voice.synthesize_with_provider("After cooldown") == (b"ID3edge", "edge-tts")
    assert attempts == ["elevenlabs", "elevenlabs"]


def test_tables_never_reach_speech():
    table = "| Restaurant | ETA |\n|---|---|\n| **Spice Hub** | 30 min |"
    assert voice.clean_spoken_reply(table) == "Spice Hub, 30 min."
    long = "Ek option hai. Doosra bhi hai. Teesra bhi. Kya mangwayein?"
    assert voice.brief_reply(long) == "Ek option hai. Kya mangwayein?"


def test_clean_spoken_reply_strips_catalog_ids_and_inline_numbers():
    raw = "Haanji, Jeera Rice (D1806) aur 1) Chaat Hub 1, 2) Tadka Cafe 73."
    assert voice.clean_spoken_reply(raw) == "Haanji, Jeera Rice aur Chaat Hub 1, Tadka Cafe 73."
    assert voice.strip_catalog_ids("Option (R104) aur D1806 ready.") == "Option aur ready."


async def test_default_deepgram_keyterms_include_jain_when_unconfigured(client, headers, monkeypatch):
    seen = []

    async def send(self, request):
        seen.append(request.url.params.get_list("keyterm"))
        return httpx.Response(
            200,
            json={"results": {"channels": [{"alternatives": [{"transcript": "Jain thali"}]}]}},
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(get_settings(), "deepgram_api_key", "dg-test")
    monkeypatch.setattr(get_settings(), "deepgram_keyterms", "")
    assert await voice.transcribe(b"speech", "audio/webm") == "Jain thali"
    assert "Jain" in seen[0] and "paneer" in seen[0] and len(seen[0]) <= 50


async def test_deepgram_low_confidence_dropped_but_short_reply_kept(client, headers, monkeypatch):
    replies = [
        {"results": {"channels": [{"alternatives": [{"transcript": "muffled noise", "confidence": 0.32}]}]}},
        {"results": {"channels": [{"alternatives": [{"transcript": "ha", "confidence": 0.95}]}]}},
    ]

    async def send(self, request):
        return httpx.Response(200, json=replies.pop(0))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(get_settings(), "deepgram_api_key", "dg-test")
    assert await voice.transcribe(b"noise", "audio/webm") == ""
    assert await voice.transcribe(b"yes", "audio/webm") == "ha"


def test_strip_catalog_ids_preserves_rupee_parens_and_cleans_broken_fragments():
    assert voice.strip_catalog_ids("Paneer Butter Masala (₹449) ready.") == "Paneer Butter Masala (₹449) ready."
    assert voice.strip_catalog_ids("Option (D1806, ₹449) ready.") == "Option (₹449) ready."
    assert voice.strip_catalog_ids("Broken (₹add here.") == "Broken add here."
    assert voice.strip_catalog_ids("Double ((R104)) here.") == "Double here."


async def test_elevenlabs_402_long_cooldown_and_edge_timeout_fallback(client, headers, monkeypatch, caplog):
    import asyncio
    import time

    monkeypatch.setattr(get_settings(), "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "elevenlabs_voice_id", "test-voice")
    monkeypatch.setattr(voice, "_elevenlabs_cooldown_until", 0.0)

    el_calls = []

    async def paywall(self, request):
        el_calls.append(1)
        return httpx.Response(402, content=b'{"detail":"paid_plan_required"}')

    edge_calls = []

    async def slow_edge(text):
        edge_calls.append(1)
        await asyncio.sleep(10)
        return b"never"

    def fast_gtts(text):
        return b"gtts-audio"

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", paywall)
    monkeypatch.setattr(voice, "_edge_audio", slow_edge)
    monkeypatch.setattr(voice, "_google_audio", fast_gtts)

    # Speed up asyncio.wait_for only to assert the 6.0s timeout value is passed.
    real_wait_for = asyncio.wait_for
    timeouts = []

    async def spy_wait_for(aw, timeout=None):
        timeouts.append(timeout)
        if timeout == 6.0:
            # Close the coroutine and raise TimeoutError immediately so the unit test stays fast.
            aw.close()
            raise TimeoutError()
        return await real_wait_for(aw, timeout=timeout)

    monkeypatch.setattr(voice.asyncio, "wait_for", spy_wait_for)

    audio, provider = await voice.synthesize_with_provider("Haanji ready")
    assert audio == b"gtts-audio" and provider == "gtts"
    assert el_calls == [1]
    # 402 triggers long (~3600s) cooldown, not 60s.
    remaining = voice._elevenlabs_cooldown_until - time.monotonic()
    assert remaining > 3000.0
    # Edge-TTS is attempted ONCE with timeout=6.0, then immediately falls back to gTTS (timeout=5.0).
    assert timeouts.count(6.0) == 1
    assert 5.0 in timeouts
