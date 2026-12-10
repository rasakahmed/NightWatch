"""Provider-agnostic LLM client (plain httpx against each provider's REST API).

complete(system, user, deadline) -> text. Primary first, fallback on any failure.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from app.config import Settings, api_key

log = logging.getLogger("nightwatch.llm")


class LLMError(Exception):
    def __init__(self, msg: str, retryable: bool = False) -> None:
        super().__init__(msg)
        self.retryable = retryable


RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _http_error(provider: str, r: httpx.Response) -> LLMError:
    return LLMError(f"{provider} HTTP {r.status_code}: {r.text[:300]}", retryable=r.status_code in RETRYABLE_STATUS)


_client: httpx.AsyncClient | None = None
_sem: asyncio.Semaphore | None = None
_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.load()
    return _settings


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
                                    timeout=httpx.Timeout(10.0, connect=3.0))
    return _client


def _semaphore() -> asyncio.Semaphore:
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(settings().max_concurrency)
    return _sem


def available() -> bool:
    s = settings()
    return bool(api_key(s.provider) or (s.fallback_provider and api_key(s.fallback_provider)))


async def _anthropic(model: str, system: str, user: str, timeout: float) -> str:
    key = api_key("anthropic")
    if not key:
        raise LLMError("ANTHROPIC_API_KEY not set")
    body = {
        "model": model,
        "max_tokens": 4000,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": settings().anthropic_effort},
    }
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    if model.startswith(("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")):
        headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
        body["fallbacks"] = "default"
    r = await _http().post("https://api.anthropic.com/v1/messages", json=body, headers=headers, timeout=timeout)
    if r.status_code != 200:
        raise _http_error("anthropic", r)
    data = r.json()
    if data.get("stop_reason") == "refusal":
        raise LLMError("anthropic refusal")
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    if not text.strip():
        raise LLMError(f"anthropic empty text (stop_reason={data.get('stop_reason')})")
    return text


async def _openai(model: str, system: str, user: str, timeout: float) -> str:
    key = api_key("openai")
    if not key:
        raise LLMError("OPENAI_API_KEY not set")
    body: dict = {"model": model, "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if model.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6")):   # reasoning models reject temperature
        if settings().openai_reasoning_effort:
            body["reasoning_effort"] = settings().openai_reasoning_effort
    else:
        body["temperature"] = 0
    r = await _http().post("https://api.openai.com/v1/chat/completions", json=body, timeout=timeout,
                           headers={"authorization": f"Bearer {key}"})
    if r.status_code != 200:
        raise _http_error("openai", r)
    return r.json()["choices"][0]["message"]["content"] or ""


async def _gemini(model: str, system: str, user: str, timeout: float) -> str:
    key = api_key("gemini")
    if not key:
        raise LLMError("GEMINI_API_KEY not set")
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": 8192}}
    if model.startswith("gemini-2"):
        budget = settings().gemini_thinking_budget
        if budget is None and "flash" in model:
            budget = 0          # 2.5 Flash thinks by default: turn it off for latency
        if budget is not None and budget >= 0:
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": budget}
    elif settings().gemini_thinking_level:
        # Gemini 3.x: thinking level (measured: "low" is fastest and exact on our rules)
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": settings().gemini_thinking_level}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    r = await _http().post(url, json=body, timeout=timeout, headers={"x-goog-api-key": key})
    if r.status_code != 200:
        raise _http_error("gemini", r)
    parts = r.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


_PROVIDERS = {"anthropic": _anthropic, "openai": _openai, "gemini": _gemini}


async def _call(provider: str, model: str, system: str, user: str, timeout: float) -> str:
    fn = _PROVIDERS.get(provider)
    if fn is None:
        raise LLMError(f"unknown provider {provider}")
    t0 = time.perf_counter()
    async with _semaphore():
        text = await asyncio.wait_for(fn(model, system, user, timeout), timeout)
    log.info("llm %s/%s ok in %.2fs", provider, model, time.perf_counter() - t0)
    return text


def _attempt_models() -> list[tuple[str, str]]:
    s = settings()
    out = [(s.provider, s.model)]
    if s.fallback_provider:
        for m in s.fallback_model.split(","):
            if m.strip() and (s.fallback_provider, m.strip()) not in out:
                out.append((s.fallback_provider, m.strip()))
    return out


async def complete(system: str, user: str, deadline: float) -> str:
    """deadline: loop.time() by which an answer is needed.

    Cycles primary -> fallbacks -> primary ... until the deadline. An overloaded / rate-limited model (503/429)
    is left at once for the next one; per-call timeout keeps one hung call from eating the whole budget.
    """
    s = settings()
    loop = asyncio.get_running_loop()
    models = _attempt_models()
    errors: list[str] = []
    i = 0
    while True:
        remaining = deadline - loop.time()
        if remaining < 0.4:
            break
        prov, model = models[i % len(models)]
        # one call may use up to timeout_s, or everything left when that is close to the end anyway
        timeout = remaining if remaining < s.timeout_s + 1.0 or len(models) == 1 and i == 0 else s.timeout_s
        try:
            return await _call(prov, model, system, user, timeout)
        except (LLMError, httpx.HTTPError, asyncio.TimeoutError, KeyError, IndexError, ValueError) as exc:
            errors.append(f"{prov}/{model}: {type(exc).__name__}: {str(exc)[:160]}")
            log.warning("llm %s/%s failed: %s", prov, model, errors[-1])
            if isinstance(exc, LLMError) and not exc.retryable and "HTTP 4" in str(exc) and len(models) == 1:
                break   # a hard client error on the only model will not get better
        i += 1
        if i % len(models) == 0:
            await asyncio.sleep(min(0.4, max(0.0, deadline - loop.time() - 0.5)))
    raise LLMError("; ".join(errors[-4:]) or "no time left")
