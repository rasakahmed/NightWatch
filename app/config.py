"""Environment settings. Keys are read from the environment only and never logged."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from ./.env without overriding real environment variables."""
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


_load_dotenv()


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "gpt-4.1", "gemini": "gemini-3.8-flash"}


@dataclass(frozen=True)
class Settings:
    provider: str
    model: str
    fallback_provider: str
    fallback_model: str
    timeout_s: float
    compile_budget_s: float
    start_compile_budget_s: float
    max_concurrency: int
    anthropic_effort: str
    openai_reasoning_effort: str
    gemini_thinking_budget: int | None
    gemini_thinking_level: str

    @staticmethod
    def load() -> "Settings":
        return Settings(
            provider=(prov := os.environ.get("LLM_PROVIDER", "anthropic").strip().lower()),
            model=os.environ.get("LLM_MODEL", "").strip() or DEFAULT_MODELS.get(prov, ""),
            fallback_provider=os.environ.get("LLM_FALLBACK_PROVIDER", "").strip().lower(),
            fallback_model=os.environ.get("LLM_FALLBACK_MODEL", "").strip(),
            timeout_s=_f("LLM_TIMEOUT_S", 3.5),
            compile_budget_s=_f("COMPILE_BUDGET_S", 5.0),
            start_compile_budget_s=_f("START_COMPILE_BUDGET_S", 6.5),
            max_concurrency=int(_f("LLM_MAX_CONCURRENCY", 16)),
            anthropic_effort=os.environ.get("ANTHROPIC_EFFORT", "low").strip().lower(),
            openai_reasoning_effort=os.environ.get("OPENAI_REASONING_EFFORT", "").strip().lower(),
            gemini_thinking_budget=(int(os.environ["GEMINI_THINKING_BUDGET"])
                                    if os.environ.get("GEMINI_THINKING_BUDGET", "").strip() else None),
            gemini_thinking_level=os.environ.get("GEMINI_THINKING_LEVEL", "low").strip().lower(),
        )


def api_key(provider: str) -> str | None:
    return {
        "anthropic": os.environ.get("ANTHROPIC_API_KEY"),
        "openai": os.environ.get("OPENAI_API_KEY"),
        "gemini": os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"),
    }.get(provider) or None
