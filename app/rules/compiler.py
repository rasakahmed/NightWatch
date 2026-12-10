"""English rule text -> compiled rule. (M2-M4 shell: cache + seeding; the LLM path arrives in M5.)"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

from app.rules.ast import CompiledRule, CompiledRuleset
from app.rules.evaluator import echoed_facts, sort_rules

log = logging.getLogger("nightwatch.compiler")


class CompilationError(Exception):
    pass


# sha256(text) -> {"when": ..., "decision": ..., "reason": ..., "freeze": ..., "stop": ...}
_CACHE: dict[str, dict] = {}


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def seed(text: str, compiled: dict) -> None:
    """Pre-load a known translation (tests, warm start). `compiled` is a compiled-rule JSON."""
    then = compiled.get("then", {})
    _CACHE[text_key(text)] = {
        "when": compiled["when"],
        "decision": then["decision"],
        "reason": then["reason"],
        "freeze": bool(then.get("freeze", False)),
        "stop": bool(compiled.get("stop", False)),
    }


def clear_cache() -> None:
    _CACHE.clear()


async def compile_text(text: str) -> dict:
    key = text_key(text)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    raise CompilationError("no compiler available for uncached text")


async def compile_ruleset(rules: Any) -> CompiledRuleset:
    if not isinstance(rules, dict):
        raise CompilationError("ruleset is not an object")
    default = rules.get("default") or {}
    enabled = [r for r in rules.get("rules") or [] if isinstance(r, dict) and r.get("enabled") is True]
    results = await asyncio.gather(*(compile_text(r.get("text", "")) for r in enabled), return_exceptions=True)
    compiled: list[CompiledRule] = []
    for r, res in zip(enabled, results):
        if isinstance(res, BaseException):
            raise CompilationError(f"rule {r.get('id')}: {res}")
        compiled.append(CompiledRule(id=r["id"], priority=r["priority"], when=res["when"],
                                     decision=res["decision"], reason=res["reason"],
                                     freeze=res["freeze"], stop=res["stop"]))
    ordered = sort_rules(compiled)
    return CompiledRuleset(
        version=str(rules.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=ordered,
        fact_names=echoed_facts(ordered),
    )
