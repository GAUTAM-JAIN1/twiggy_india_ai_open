"""OpenAI-compatible streaming transport for native tool calls."""

import asyncio
import hashlib
import json
import logging
import math
import random
import time
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from uuid import uuid4

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, AsyncOpenAI

from app.config import get_settings
from app.mcp_server import ARGUMENTS, TOOLS

logger = logging.getLogger(__name__)

# The eval runner opts in per request. Mutable records follow the ASGI task
# context, including final chunks with usage but no text or tool choices.
usage_log: ContextVar[list[dict] | None] = ContextVar("usage_log", default=None)

TURN_TIMEOUT_SECONDS = 110
DEFAULT_GROQ_429_COOLDOWN_SECONDS = 60.0
MAX_WAIT_ALL_KEYS_COOLDOWN_SECONDS = 10.0
# Honor long provider cooldowns across turns without tying up a chat session.
# Groq keys are tracked per SHA-256 key fingerprint so raw keys never sit in this map.
_retry_at: dict[tuple[str, str], float] = {}
_groq_rr_index = 0

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.8-flash"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
}


class ModelUnavailable(Exception):
    pass


def _groq_key_id(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def reset_groq_key_state() -> None:
    """Clear in-memory Groq rotation index and cooldown state (used by tests)."""
    global _groq_rr_index
    _groq_rr_index = 0
    _retry_at.clear()


def _parse_retry_after(retry_after: str | None, default: float = DEFAULT_GROQ_429_COOLDOWN_SECONDS) -> float:
    """Parse Retry-After header (seconds or HTTP date) with a positive default fallback."""
    if retry_after:
        try:
            value = float(retry_after)
        except ValueError:
            try:
                value = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                value = 0.0
        if math.isfinite(value) and value > 0:
            return value
    return default


def _pick_groq_key(
    keys: list[str],
    *,
    exclude: set[str] | None = None,
    advance: bool = True,
) -> tuple[str | None, float]:
    """Select the next non-cooled Groq API key via round-robin.

    Returns (api_key, 0.0) when a healthy key is available, or (None, shortest_remaining_s)
    when every configured key is either on cooldown or excluded.
    """
    global _groq_rr_index
    if not keys:
        return None, 0.0
    now = time.monotonic()
    excluded = exclude or set()
    n = len(keys)
    start = _groq_rr_index % n
    for offset in range(n):
        idx = (start + offset) % n
        candidate = keys[idx]
        if candidate in excluded:
            continue
        if _retry_at.get(("groq", _groq_key_id(candidate)), 0.0) <= now:
            if advance:
                _groq_rr_index = (idx + 1) % n
            return candidate, 0.0
    shortest = min(max(0.0, _retry_at.get(("groq", _groq_key_id(k)), 0.0) - now) for k in keys)
    return None, shortest


def connect():
    cfg = get_settings()
    url, default = PROVIDERS[cfg.llm_provider]
    if cfg.llm_provider == "groq":
        keys = cfg.groq_api_key_list()
        if not keys:
            raise ModelUnavailable("Configure GROQ_API_KEY or GROQ_API_KEYS to use Genie.")
        selected, _ = _pick_groq_key(keys, advance=False)
        key = selected or keys[0]
    else:
        key = getattr(cfg, f"{cfg.llm_provider}_api_key")
        if not key:
            raise ModelUnavailable(f"Configure {cfg.llm_provider.upper()}_API_KEY to use Genie.")
    return AsyncOpenAI(api_key=key, base_url=url, timeout=25, max_retries=0), cfg.llm_model or default


def _retry_delay(attempt: int, retry_after: str | None) -> float:
    """Retry-After may be a delay in seconds or an HTTP date."""
    minimum = 0.0
    if retry_after:
        try:
            minimum = float(retry_after)
        except ValueError:
            try:
                minimum = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                minimum = 0.0
    base = 2**attempt
    return max(base, minimum if math.isfinite(minimum) else 0) + random.uniform(0, base / 2)


async def _open_stream(client, options, record):
    # Own the retry budget here. Once streaming starts, never replay a partial turn.
    provider = record["provider"]
    if provider == "groq":
        groq_keys = get_settings().groq_api_key_list()
        if len(groq_keys) > 1:
            return await _open_groq_stream(client, options, record, groq_keys)
    return await _open_single_key_stream(client, options, record)


async def _open_groq_stream(client, options, record, keys: list[str]):
    deadline = time.monotonic() + TURN_TIMEOUT_SECONDS
    transient_retries = 0
    rate_limit_retries = 0
    waited_all_cooldown = False
    tried_on_429: set[str] = set()

    active_key, shortest = _pick_groq_key(keys)
    if active_key is None:
        if shortest <= MAX_WAIT_ALL_KEYS_COOLDOWN_SECONDS and time.monotonic() + shortest < deadline:
            waited_all_cooldown = True
            await asyncio.sleep(shortest)
            active_key, shortest = _pick_groq_key(keys)
        if active_key is None:
            raise ModelUnavailable(
                f"Provider quota exhausted (HTTP 429). Retry in {max(1, math.ceil(shortest))} seconds."
            )

    while True:
        current_api_key = getattr(client, "api_key", None)
        if current_api_key == active_key or not hasattr(client, "with_options"):
            req_client = client
        else:
            req_client = client.with_options(api_key=active_key)
        try:
            return await req_client.chat.completions.create(**options)
        except (APIConnectionError, APITimeoutError) as exc:
            if transient_retries < 2:
                delay = 0.4 * (2**transient_retries) + random.uniform(0, 0.25)
                if time.monotonic() + delay < deadline:
                    transient_retries += 1
                    await asyncio.sleep(delay)
                    continue
            raise ModelUnavailable(
                "Model connection failed. Please try again."
            ) from exc
        except APIStatusError as exc:
            if exc.status_code == 429:
                cooldown = _parse_retry_after(exc.response.headers.get("retry-after"))
                key_id = _groq_key_id(active_key)
                _retry_at[("groq", key_id)] = time.monotonic() + cooldown
                tried_on_429.add(active_key)
                next_key, _ = _pick_groq_key(keys, exclude=tried_on_429)
                if next_key is not None:
                    rate_limit_retries += 1
                    record["rate_limit_retries"] = rate_limit_retries
                    logger.warning(
                        "Groq key %s hit HTTP 429 (cooldown %.0fs); rotating immediately.",
                        key_id,
                        cooldown,
                    )
                    active_key = next_key
                    continue
                now = time.monotonic()
                shortest_all = min(
                    max(0.0, _retry_at.get(("groq", _groq_key_id(k)), 0.0) - now) for k in keys
                )
                if (
                    not waited_all_cooldown
                    and shortest_all <= MAX_WAIT_ALL_KEYS_COOLDOWN_SECONDS
                    and now + shortest_all < deadline
                ):
                    waited_all_cooldown = True
                    tried_on_429.clear()
                    await asyncio.sleep(shortest_all)
                    next_key, shortest_after = _pick_groq_key(keys)
                    if next_key is not None:
                        rate_limit_retries += 1
                        record["rate_limit_retries"] = rate_limit_retries
                        active_key = next_key
                        continue
                    shortest_all = shortest_after
                raise ModelUnavailable(
                    f"Provider quota exhausted (HTTP 429). Retry in {max(1, math.ceil(shortest_all))} seconds."
                ) from exc
            if exc.status_code in {500, 502, 503, 504} and transient_retries < 2:
                delay = 0.4 * (2**transient_retries) + random.uniform(0, 0.25)
                if time.monotonic() + delay < deadline:
                    transient_retries += 1
                    await asyncio.sleep(delay)
                    continue
            if exc.status_code in {400, 422}:
                if exc.code == "tool_use_failed":
                    raise
                error = str(exc).lower().replace(" ", "_")
                if "reasoning_effort" in options and "reasoning_effort" in error:
                    del options["reasoning_effort"]
                    continue
                if "max_tokens" in options and "max_tokens" in error:
                    del options["max_tokens"]
                    continue
                if "stream_options" in options and (
                    "stream_options" in error or "include_usage" in error
                ):
                    del options["stream_options"]
                    continue
            raise ModelUnavailable(
                f"Model request failed (HTTP {exc.status_code}). Please try again."
            ) from exc


async def _open_single_key_stream(client, options, record):
    key = (record["provider"], record["model"])
    remaining = _retry_at.get(key, 0) - time.monotonic()
    if remaining > 0:
        raise ModelUnavailable(
            f"Provider quota exhausted (HTTP 429). Retry in {math.ceil(remaining)} seconds."
        )
    retries = 0
    transient_retries = 0
    deadline = time.monotonic() + TURN_TIMEOUT_SECONDS
    while True:
        try:
            return await client.chat.completions.create(**options)
        except (APIConnectionError, APITimeoutError) as exc:
            if transient_retries < 2:
                delay = 0.4 * (2**transient_retries) + random.uniform(0, 0.25)
                if time.monotonic() + delay < deadline:
                    transient_retries += 1
                    await asyncio.sleep(delay)
                    continue
            raise ModelUnavailable(
                "Model connection failed. Please try again."
            ) from exc
        except APIStatusError as exc:
            if exc.status_code == 429 and retries < 4:
                delay = _retry_delay(retries, exc.response.headers.get("retry-after"))
                if time.monotonic() + delay >= deadline:
                    _retry_at[key] = time.monotonic() + delay
                    raise ModelUnavailable(
                        f"Provider quota exhausted (HTTP 429). Retry in {math.ceil(delay)} seconds."
                    ) from exc
                retries += 1
                record["rate_limit_retries"] = retries
                await asyncio.sleep(delay)
                continue
            if exc.status_code in {500, 502, 503, 504} and transient_retries < 2:
                delay = 0.4 * (2**transient_retries) + random.uniform(0, 0.25)
                if time.monotonic() + delay < deadline:
                    transient_retries += 1
                    await asyncio.sleep(delay)
                    continue
            if exc.status_code in {400, 422}:
                if exc.code == "tool_use_failed":
                    raise
                error = str(exc).lower().replace(" ", "_")
                if "reasoning_effort" in options and "reasoning_effort" in error:
                    del options["reasoning_effort"]
                    continue
                if "max_tokens" in options and "max_tokens" in error:
                    del options["max_tokens"]
                    continue
                if "stream_options" in options and (
                    "stream_options" in error or "include_usage" in error
                ):
                    del options["stream_options"]
                    continue
            raise ModelUnavailable(
                f"Model request failed (HTTP {exc.status_code}). Please try again."
            ) from exc


def _tool_schema(name, *, narrow=False):
    # Only send useful argument constraints, without Pydantic titles and defaults.
    schema = ARGUMENTS[name].model_json_schema()
    schema.pop("title", None)
    if narrow:
        # The controller supplies the rest from the authenticated profile and
        # the user's request. Never let the model raise a cap or discard a cart.
        fields = {
            "search_restaurants": ("query", "cuisine"),
            "get_menu": ("restaurant_id",),
            "add_to_cart": ("dish_id",),
        }.get(name)
        if fields:
            schema["properties"] = {k: {"type": "string"} for k in fields}
            schema["required"] = list(fields)
    for prop in schema["properties"].values():
        prop.pop("title", None)
        prop.pop("default", None)
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": TOOLS[name].__doc__.strip().splitlines()[0],
            "parameters": schema,
        },
    }


async def completion(
    client,
    model,
    messages,
    allowed,
    required=None,
    *,
    max_tokens: int | None = None,
    extra_schemas: list[dict] | None = None,
):
    # A tool call may be rejected by Groq inside the SSE stream. Only retry the
    # planning round once, never replay text or an executed tool.
    emitted = False
    try:
        async for part in _completion(
            client, model, messages, allowed, required, max_tokens=max_tokens, extra_schemas=extra_schemas
        ):
            emitted = True
            yield part
    except APIError as exc:
        if emitted or exc.code != "tool_use_failed":
            raise
        async for part in _completion(
            client, model, messages, allowed, required, retry=True, max_tokens=max_tokens, extra_schemas=extra_schemas
        ):
            yield part


async def _completion(
    client,
    model,
    messages,
    allowed,
    required,
    *,
    retry=False,
    max_tokens: int | None = None,
    extra_schemas: list[dict] | None = None,
):
    narrow = bool(required and allowed == [required])
    tools = [_tool_schema(name, narrow=narrow) for name in ([required] if required else allowed)]
    if not required and extra_schemas:
        tools.extend(extra_schemas)
    choice = {"type": "function", "function": {"name": required}} if required else "auto"
    request_messages = messages
    if retry:
        if required:
            choice = "required"
            hint = f"Call {required} now with valid arguments. No prose."
        else:
            choice = "auto"
            hint = "Call only tools from the provided tool list with valid JSON arguments, or reply in plain text."
        request_messages = [
            *messages,
            {"role": "user", "content": hint},
        ]
    log = usage_log.get()
    record = {"model": model, "provider": get_settings().llm_provider}
    options = {
        "model": model,
        "messages": request_messages,
        "tools": tools,
        "tool_choice": choice,
        "stream": True,
    }
    options["stream_options"] = {"include_usage": True}
    if max_tokens is not None:
        options["max_tokens"] = max_tokens
    if record["provider"] == "groq" and model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}:
        options["reasoning_effort"] = "low"
    stream = await _open_stream(client, options, record)
    if log is not None:
        log.append(record)
    calls = {}
    content = ""
    async with stream:
        async for chunk in stream:
            if log is not None:
                raw = chunk.model_dump(exclude_none=True)
                usage = (raw.get("x_groq") or {}).get("usage", {}) or {}
                usage = {**usage, **(raw.get("usage") or {})}
                if usage:
                    record.update(
                        {
                            k: usage[k]
                            for k in ("prompt_tokens", "completion_tokens", "cost")
                            if k in usage
                        }
                    )
                    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                    if cached is not None:
                        record["cached_tokens"] = cached
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta.content:
                content += delta.content
                yield delta.content
            for part in delta.tool_calls or []:
                entry = calls.setdefault(
                    part.index,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                if part.id:
                    entry["id"] = part.id
                if part.function:
                    entry["function"]["name"] += part.function.name or ""
                    entry["function"]["arguments"] += part.function.arguments or ""
                # Preserve Gemini thought signatures across tool rounds.
                if getattr(part, "extra_content", None):
                    entry["extra_content"] = part.extra_content
            if choice.finish_reason in {"length", "content_filter"}:
                raise ModelUnavailable("Genie could not complete this response. Please try again.")
    if calls:
        for call in calls.values():
            call["id"] = call["id"] or uuid4().hex
        messages.append(
            {"role": "assistant", "content": content or None, "tool_calls": list(calls.values())}
        )
        for call in calls.values():
            fn = call["function"]
            try:
                args = json.loads(fn["arguments"] or "{}")
            except ValueError:
                args = None
            yield call["id"], fn["name"], args
    elif not content:
        raise ModelUnavailable("Genie received an empty response. Please try again.")
