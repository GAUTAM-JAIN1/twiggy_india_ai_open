"""Authenticated voice providers. No user audio or text is logged or stored."""

import asyncio
import io
import logging
import re
import time
from urllib.parse import quote

import aiohttp
import edge_tts
import httpx
from edge_tts.exceptions import EdgeTTSException
from gtts import gTTS, gTTSError

from app.config import get_settings

_speech_slots = asyncio.Semaphore(2)
logger = logging.getLogger(__name__)


class VoiceUnavailable(Exception):
    pass


_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _flatten_tables(text: str) -> str:
    """Turn Markdown tables into plain sentences. Header and rule rows are dropped."""
    lines, out = text.splitlines(), []
    for i, line in enumerate(lines):
        if "|" in line:
            following = lines[i + 1] if i + 1 < len(lines) else ""
            if _TABLE_RULE.match(line) or ("|" in following and _TABLE_RULE.match(following)):
                continue
            cells = [c.strip() for c in line.split("|") if c.strip()]
            line = ", ".join(cells) + ("." if line.lstrip().startswith("|") else "")
        out.append(line)
    return "\n".join(out)


_CATALOG_ID_IN_PARENS_PREFIX = re.compile(r"\(\s*[DR]\d{2,6}\s*[,;:/-]\s*")
_CATALOG_ID_IN_PARENS_SUFFIX = re.compile(r"\s*[,;:/-]\s*[DR]\d{2,6}\s*\)")
_CATALOG_ID_PARENS = re.compile(r"\s*\(\s*[DR]\d{2,6}\s*\)")
_CATALOG_ID_TOKEN = re.compile(r"\b[DR]\d{3,6}\b")
_BROKEN_RUPEE_OPEN_PAREN = re.compile(r"\(\s*₹(?=\s*[A-Za-z])")


def strip_catalog_ids(text: str) -> str:
    """Remove leaked internal catalog IDs like (D1806) or R104 without corrupting rupee amounts."""
    text = _CATALOG_ID_IN_PARENS_PREFIX.sub("(", text)
    text = _CATALOG_ID_IN_PARENS_SUFFIX.sub(")", text)
    text = _CATALOG_ID_PARENS.sub("", text)
    text = _CATALOG_ID_TOKEN.sub("", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = _BROKEN_RUPEE_OPEN_PAREN.sub("", text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return re.sub(r"\s+([,.?!])", r"\1", text)


def clean_spoken_reply(text: str) -> str:
    """Remove formatting while retaining the words, amounts and Indian scripts."""
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", _flatten_tables(text))
    text = strip_catalog_ids(text)
    text = re.sub(r"(?m)^\s*(?:[-+•>]+|\d+[.)])\s+", "", text)
    # Strip inline list markers like "1) Chaat Hub, 2) Tadka Cafe" without corrupting "(₹449) ".
    text = re.sub(r"(?:(?<=^)|(?<=[\s,;:]))\d{1,2}[.)]\s+", "", text)
    text = re.sub(r"[*_#~\x60|]|[\U0001F000-\U0001FAFF\u2600-\u27BF\ufe0f\u200d\u20e3]", "", text)
    return " ".join(text.split())


def brief_reply(text: str, limit: int = 2) -> str:
    """Cap free model prose for voice, keeping a closing question if there is one."""
    text = clean_spoken_reply(text)
    parts = re.split(r"(?<=[.?!।])(?<!Rs\.)\s+", text)
    if len(parts) <= limit:
        return text
    keep = [*parts[: limit - 1], parts[-1]] if parts[-1].endswith("?") else parts[:limit]
    return " ".join(keep)


def sanitize_for_speech(text: str) -> str:
    text = clean_spoken_reply(text)
    text = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", text)
    text = re.sub(r"(?:₹|\b(?:Rs\.?|INR))\s*(\d+(?:\.\d+)?)", r"\1 rupees", text)
    text = re.sub(r"(\d+)\s*[-–]\s*(\d+)", r"\1 to \2", text)
    return text.replace("₹", "rupees")


# Food words only. Never prime Whisper with "haan"/"confirm": an echoed prompt
# on silence must not be able to look like checkout consent.
_WHISPER_PROMPT = (
    "Indian Hinglish food ordering, written in Roman script: bhai menu dikhao, "
    "paneer biryani, masala dosa, butter naan, kitne ka hai, jain khana, spicy nahi."
)
_HALLUCINATIONS = {
    "", "you", "so", "the", "hmm", "uh", "um", "bye", "thank you", "thank you very much",
    "thanks for watching", "thanks for listening", "subtitles by", "like and subscribe",
}
_ALLOWED_WHISPER_LANGS = {"en", "hi", "ur", "english", "hindi", "urdu"}
_SUBTITLE_SPAM = re.compile(r"altyaz|subtitles?\s+by|amara\.org|caption(?:s|ed)?\s+by", re.IGNORECASE)
_DEFAULT_DEEPGRAM_KEYTERMS = (
    "Jain", "paneer", "biryani", "dosa", "naan", "thali", "paratha", "tadka",
    "chaat", "dal", "masala", "spicy", "mild", "veg", "nonveg", "eggetarian",
    "haan", "haanji", "dikhao", "mangwa", "Bengaluru", "Mumbai", "Delhi",
    "Hyderabad", "Pune", "Chennai",
)
_ELEVENLABS_VOICE_SETTINGS = {
    "stability": 0.45,
    "similarity_boost": 0.78,
    "style": 0.15,
    "use_speaker_boost": True,
}
_ELEVENLABS_COOLDOWN_STATUSES = {401, 402, 403, 404, 429}
_ELEVENLABS_AUTH_COOLDOWN_SECONDS = 3600.0
_ELEVENLABS_COOLDOWN_SECONDS = 60.0
_elevenlabs_cooldown_until: float = 0.0
_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}


def _client() -> httpx.AsyncClient:
    """Pooled per event loop, so each voice turn skips a fresh TLS handshake."""
    loop = asyncio.get_running_loop()
    for stale in [known for known in _clients if known.is_closed()]:
        del _clients[stale]
    if loop not in _clients:
        _clients[loop] = httpx.AsyncClient(timeout=12.0)
    return _clients[loop]


async def _whisper(audio: bytes, mime: str, key: str) -> str:
    ext = next((e for e in ("wav", "mp4", "ogg", "mp3") if e in mime), "webm")
    response = await _client().post(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {key}"},
        files={"file": (f"utterance.{ext}", audio, mime)},
        data={
            "model": "whisper-large-v3-turbo",
            "temperature": "0",
            "response_format": "verbose_json",
            "prompt": _WHISPER_PROMPT,
        },
        timeout=5.0,
    )
    response.raise_for_status()
    payload = response.json()
    language = str(payload.get("language") or "").strip().lower()
    if language and language not in _ALLOWED_WHISPER_LANGS:
        logger.warning("Rejecting Whisper transcript due to disallowed language: %s", language)
        return ""
    text = str(payload["text"]).strip()
    if _SUBTITLE_SPAM.search(text):
        logger.warning("Rejecting Whisper transcript due to subtitle spam.")
        return ""
    plain = text.lower().strip(" .!?,")
    segments = payload.get("segments") or []
    if segments:
        silence = sum(s.get("no_speech_prob", 0) for s in segments) / len(segments)
        logprob = sum(s.get("avg_logprob", 0) for s in segments) / len(segments)
        if silence > 0.6 and logprob < -1.0:
            return ""
        if silence > 0.3 and len(plain) >= 8 and plain in _WHISPER_PROMPT.lower():
            return ""
    return "" if plain in _HALLUCINATIONS else text


async def transcribe(audio: bytes, mime: str) -> str:
    cfg = get_settings()
    deepgram_key = cfg.deepgram_api_key.strip()
    groq_key = cfg.groq_api_key.strip()
    if deepgram_key:
        headers = {"Authorization": f"Token {deepgram_key}", "Content-Type": mime}
        for model in ("nova-3", "nova-2"):
            params = [("model", model), ("language", "multi"), ("smart_format", "true")]
            if model == "nova-3":
                configured = [t.strip() for t in cfg.deepgram_keyterms.split(",") if t.strip()]
                seen = set()
                merged = []
                for term in (*configured, *_DEFAULT_DEEPGRAM_KEYTERMS):
                    key = term.casefold()
                    if key not in seen:
                        seen.add(key)
                        merged.append(term)
                    if len(merged) >= 50:
                        break
                params.extend(("keyterm", t) for t in merged)
            try:
                resp = await _client().post(
                    "https://api.deepgram.com/v1/listen",
                    headers=headers, params=params, content=audio, timeout=12.0,
                )
                resp.raise_for_status()
                alt = resp.json()["results"]["channels"][0]["alternatives"][0]
                confidence = alt.get("confidence")
                if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and confidence < 0.50:
                    logger.info("Dropping low-confidence Deepgram transcript (%.2f).", confidence)
                    return ""
                text = alt["transcript"]
                if isinstance(text, str):
                    return text.strip()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403, 413):
                    logger.warning("Deepgram STT failed with HTTP %s; skipping remaining Deepgram models.", exc.response.status_code)
                    break
                logger.warning("Deepgram STT (%s) failed with HTTP %s.", model, exc.response.status_code)
            except (httpx.RequestError, ValueError, KeyError, TypeError, IndexError) as exc:
                logger.warning("Deepgram STT (%s) failed (%s).", model, type(exc).__name__)
                continue
        logger.warning("Deepgram STT unavailable; falling back to Groq Whisper.")
    if groq_key:
        try:
            return await _whisper(audio, mime, groq_key)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Groq Whisper STT failed (%s).", type(exc).__name__)
            raise VoiceUnavailable("Audio transcription unavailable.") from exc
    if deepgram_key:
        raise VoiceUnavailable("Audio transcription unavailable.")
    raise VoiceUnavailable("Speech recognition is not configured.")


async def _elevenlabs_audio(text: str) -> bytes:
    cfg = get_settings()
    voice_id = quote(cfg.elevenlabs_voice_id.strip(), safe="")
    response = await _client().post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        params={"output_format": "mp3_44100_64"},
        headers={"xi-api-key": cfg.elevenlabs_api_key.strip(), "Accept": "audio/mpeg"},
        json={
            "text": text,
            "model_id": cfg.elevenlabs_model_id,
            "voice_settings": _ELEVENLABS_VOICE_SETTINGS,
        },
        timeout=8.0,
    )
    response.raise_for_status()
    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime and mime not in {"audio/mpeg", "audio/mp3", "application/octet-stream"}:
        raise VoiceUnavailable("Unexpected ElevenLabs response format.")
    return response.content


async def _edge_audio(text: str) -> bytes:
    speaker = edge_tts.Communicate(text, voice=get_settings().edge_tts_voice)
    audio = bytearray()
    async for chunk in speaker.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise VoiceUnavailable("Empty Edge response.")
    return bytes(audio)


def _google_audio(text: str) -> bytes:
    buffer = io.BytesIO()
    gTTS(text=text, lang="en", tld="co.in", timeout=5.0).write_to_fp(buffer)
    return buffer.getvalue()


async def synthesize(text: str) -> bytes:
    """Keep the byte-only interface for callers that don't need provider metadata."""
    audio, _ = await synthesize_with_provider(text)
    return audio


async def synthesize_with_provider(text: str) -> tuple[bytes, str]:
    global _elevenlabs_cooldown_until
    text = sanitize_for_speech(text)
    if not text:
        raise VoiceUnavailable("No speakable text.")
    cfg = get_settings()
    if cfg.elevenlabs_api_key.strip() and cfg.elevenlabs_voice_id.strip():
        remaining = _elevenlabs_cooldown_until - time.monotonic()
        if remaining > 0:
            logger.warning(
                "ElevenLabs TTS skipped due to cooldown (%.0fs remaining); falling back to Edge-TTS/gTTS.",
                remaining,
            )
        else:
            try:
                # Bound the entire request, including all body reads, to eight seconds.
                audio = await asyncio.wait_for(_elevenlabs_audio(text), timeout=8.0)
                if audio:
                    return audio, "elevenlabs"
                logger.warning("ElevenLabs returned empty audio; falling back to Edge-TTS/gTTS.")
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                body = " ".join(exc.response.text.split())[:160]
                if status in _ELEVENLABS_COOLDOWN_STATUSES:
                    duration = (
                        _ELEVENLABS_AUTH_COOLDOWN_SECONDS
                        if status in (401, 402)
                        else _ELEVENLABS_COOLDOWN_SECONDS
                    )
                    _elevenlabs_cooldown_until = time.monotonic() + duration
                logger.warning(
                    "ElevenLabs TTS failed (HTTP %s: %s); falling back to Edge-TTS/gTTS.",
                    status,
                    body,
                )
            except (TimeoutError, httpx.HTTPError, VoiceUnavailable, ValueError) as exc:
                logger.warning(
                    "ElevenLabs TTS failed (%s: %s); falling back to Edge-TTS/gTTS.",
                    type(exc).__name__,
                    str(exc)[:160],
                )
    else:
        logger.warning(
            "ElevenLabs TTS skipped (ELEVENLABS_API_KEY or ELEVENLABS_VOICE_ID not set); "
            "falling back to Edge-TTS/gTTS."
        )

    async with _speech_slots:
        try:
            return await asyncio.wait_for(_edge_audio(text), timeout=6.0), "edge-tts"
        except (
            TimeoutError,
            aiohttp.ClientError,
            EdgeTTSException,
            VoiceUnavailable,
            OSError,
            RuntimeError,
            ValueError,
        ):
            logger.warning("Edge-TTS failed or timed out (6s); falling back to gTTS.")
            # Edge may fail during iteration, including after partial audio.
            try:
                audio = await asyncio.wait_for(asyncio.to_thread(_google_audio, text), timeout=5.0)
                if audio:
                    return audio, "gtts"
            except (TimeoutError, gTTSError, OSError, ValueError, RuntimeError):
                raise VoiceUnavailable("Speech synthesis unavailable.") from None
            raise VoiceUnavailable("Speech synthesis unavailable.") from None
