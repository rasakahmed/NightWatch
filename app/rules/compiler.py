"""English rule text -> compiled rule.

Pipeline per rule: cache -> deterministic outcome parse -> LLM condition -> deterministic checks
(one retry with the errors) -> cache. Compiled once per text (sha256), so every night that sends the
same text gets the same rule (determinism).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import Any

from app.rules import llm
from app.rules.ast import (DECISIONS, LIST_OPERATORS, MAX_DEPTH, OPERATORS, REASONS, CompiledRule,
                           CompiledRuleset, depth, iter_leaves)
from app.rules.evaluator import echoed_facts, sort_rules
from app.rules.keywords import ALL_KEYWORDS, UNDEFINED_PREFIX
from app.rules.prompt import SYSTEM_PROMPT, batch_message
from app.validator import AGE_BANDS, ENTRY_MODES, EVENT_TYPES, RAILS, SEGMENTS, VERDICTS

log = logging.getLogger("nightwatch.compiler")


class CompilationError(Exception):
    pass


# sha256(text) -> {"when", "decision", "reason", "freeze", "stop"}
_CACHE: dict[str, dict] = {}
_INFLIGHT: dict[str, asyncio.Future] = {}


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


# ------------------------------------------------------------------ deterministic outcome parse
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')
REASON_PHRASES = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}


def strip_quoted(text: str) -> str:
    return _QUOTED.sub(" ", text)


def parse_outcome(text: str) -> dict:
    """Returns {"decision","reason","freeze","stop"}; a part that is not certain is None."""
    t = strip_quoted(text).lower().replace("’", "'")
    decisions = set()
    if re.search(r"\bapprov", t):
        decisions.add("APPROVE")
    if re.search(r"\bhold\b|\bheld\b", t):
        decisions.add("HOLD")
    if re.search(r"\bdeclin", t):
        decisions.add("DECLINE")
    reasons = {code for phrase, code in REASON_PHRASES.items() if phrase in t}
    stop_true = "further rules" in t
    stop_false = "checking the rest" in t or "keep checking" in t
    return {
        "decision": next(iter(decisions)) if len(decisions) == 1 else None,
        "reason": next(iter(reasons)) if len(reasons) == 1 else None,
        "freeze": bool(re.search(r"\bfreez", t)),
        "stop": True if stop_true and not stop_false else False if stop_false and not stop_true else None,
    }


# ------------------------------------------------------------------ parsing LLM output
def extract_json(raw: str) -> Any:
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```\s*$", "", s)
    try:
        return json.loads(s)
    except ValueError:
        pass
    start = s.find("{")
    if start < 0:
        raise ValueError("no JSON object in output")
    dec = json.JSONDecoder()
    obj, _ = dec.raw_decode(s[start:])
    return obj


def _normalize_value(v: Any) -> Any:
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_normalize_value(x) for x in v]
    return v


def normalize_cond(c: Any) -> Any:
    if not isinstance(c, dict):
        raise ValueError(f"condition is not an object: {c!r}")
    if "fact" in c:
        leaf = {"fact": c["fact"], "op": c.get("op"), "value": _normalize_value(c.get("value"))}
        if leaf["op"] == "is_missing":
            leaf["value"] = None
        return leaf
    keys = [k for k in ("all", "any", "not") if k in c]
    if len(keys) != 1:
        raise ValueError(f"condition must have exactly one of all/any/not/fact: {c!r}")
    k = keys[0]
    if k == "not":
        return {"not": normalize_cond(c["not"])}
    if not isinstance(c[k], list):
        raise ValueError(f"{k} must be a list")
    return {k: [normalize_cond(x) for x in c[k]]}


# ------------------------------------------------------------------ deterministic checks
_ENUM_STRINGS = SEGMENTS | AGE_BANDS | RAILS | ENTRY_MODES | VERDICTS | EVENT_TYPES
_WINDOW = re.compile(r"_(\d+)m(?:_inc)?$")


def _numbers_in(text: str) -> set[int]:
    return {int(m) for m in re.findall(r"-?\d+", text.replace(",", ""))}


def _quoted_strings(text: str) -> set[str]:
    return {m[1:-1] for m in _QUOTED.findall(text)}


def check_rule(text: str, rule: dict, outcome: dict) -> list[str]:
    errs: list[str] = []
    when = rule.get("when")
    try:
        if depth(when) > MAX_DEPTH:
            errs.append(f"nesting deeper than {MAX_DEPTH}")
    except Exception:
        errs.append("bad condition structure")
        return errs
    nums = _numbers_in(text)
    quoted = _quoted_strings(text)
    unquoted = strip_quoted(text).lower()
    for leaf in iter_leaves(when):
        fact, op, value = leaf.get("fact"), leaf.get("op"), leaf.get("value")
        if not isinstance(fact, str) or not (fact in ALL_KEYWORDS or fact.startswith(UNDEFINED_PREFIX)):
            errs.append(f"unknown keyword {fact!r} (use a table keyword or undefined:<slug>)")
            continue
        if op not in OPERATORS:
            errs.append(f"unknown operator {op!r}")
            continue
        if op in LIST_OPERATORS and not isinstance(value, list):
            errs.append(f"{op} on {fact} needs a list value")
        values = value if isinstance(value, list) else [value]
        if op != "is_missing":
            for v in values:
                if isinstance(v, bool) or v is None:
                    continue
                if isinstance(v, int):
                    if v not in nums:
                        errs.append(f"number {v} for {fact} does not appear in the text")
                elif isinstance(v, str):
                    if v not in quoted and v not in _ENUM_STRINGS:
                        errs.append(f"string {v!r} for {fact} is neither quoted in the text nor a published enum value")
                else:
                    errs.append(f"unsupported value {v!r} for {fact}")
        m = _WINDOW.search(fact)
        if m and fact in ALL_KEYWORDS:
            n = m.group(1)
            if not re.search(rf"\b{n}\s*(?:-\s*)?minutes?\b", unquoted):
                errs.append(f"{fact} has a {n}-minute window but the text has no '{n} minutes'")
        if op == "gte" and not re.search(r"or more|at least|or greater|or above|or higher", unquoted):
            errs.append("gte used but the text has no 'or more'/'at least'")
        if op == "lte" and not re.search(r"or less|no more than|at most|or fewer|or lower|or below|ago or less", unquoted):
            errs.append("lte used but the text has no 'or less'/'no more than'")
        if op == "gt" and not re.search(r"more than|greater than|over|exceeds|above|longer than", unquoted):
            errs.append("gt used but the text has no 'more than'")
        if op == "lt" and not re.search(r"less than|fewer than|under|below|shorter than", unquoted):
            errs.append("lt used but the text has no 'less than'")
    then = rule.get("then") if isinstance(rule.get("then"), dict) else {}
    if outcome.get("decision") is None and then.get("decision") not in DECISIONS:
        errs.append("then.decision must be APPROVE/HOLD/DECLINE")
    if outcome.get("reason") is None and then.get("reason") not in REASONS:
        errs.append("then.reason must be a reason code")
    return errs


def _finalize(rule: dict, outcome: dict) -> dict:
    then = rule.get("then") or {}
    decision = outcome["decision"] or then.get("decision")
    reason = outcome["reason"] or then.get("reason")
    stop = outcome["stop"] if outcome["stop"] is not None else bool(rule.get("stop"))
    if decision not in DECISIONS or reason not in REASONS:
        raise ValueError("outcome could not be determined")
    return {"when": rule["when"], "decision": decision, "reason": reason,
            "freeze": bool(outcome["freeze"]) and decision == "DECLINE", "stop": bool(stop)}


def _coerce_undefined(when: Any) -> Any:
    """Last resort: any fact that is not a keyword becomes undefined (always missing)."""
    if isinstance(when, dict) and "fact" in when:
        f = when["fact"]
        if not isinstance(f, str) or not (f in ALL_KEYWORDS or f.startswith(UNDEFINED_PREFIX)):
            return {**when, "fact": UNDEFINED_PREFIX + re.sub(r"\W+", "_", str(f))[:40]}
        return when
    if isinstance(when, dict):
        return {k: ([_coerce_undefined(x) for x in v] if isinstance(v, list) else _coerce_undefined(v))
                for k, v in when.items()}
    return when


def _parse_batch(raw: str, keys: list[str]) -> dict[str, Any]:
    obj = extract_json(raw)
    if isinstance(obj, dict) and isinstance(obj.get("rules"), list):
        items = obj["rules"]
    elif isinstance(obj, list):
        items = obj
    elif isinstance(obj, dict) and "when" in obj and len(keys) == 1:
        items = [obj]
    else:
        raise ValueError("expected {\"rules\": [...]}")
    out: dict[str, Any] = {}
    keyed = all(isinstance(it, dict) and it.get("key") in keys for it in items)
    for pos, it in enumerate(items):
        k = it.get("key") if keyed else (keys[pos] if pos < len(keys) else None)
        if k is None or not isinstance(it, dict) or "when" not in it:
            continue
        try:
            out[k] = {**it, "when": normalize_cond(it["when"])}
        except (ValueError, TypeError, KeyError) as exc:
            out[k] = ValueError(f"invalid condition: {exc}")
    return out


async def _llm_compile_many(texts: list[str], deadline: float) -> list[Any]:
    """Compile several texts with ONE LLM request (plus one retry request for failures)."""
    n = len(texts)
    keys = [f"r{i + 1}" for i in range(n)]
    outcomes = [parse_outcome(t) for t in texts]
    results: list[Any] = [None] * n
    best: list[dict | None] = [None] * n
    errors: list[str | None] = [None] * n
    pending = list(range(n))
    loop = asyncio.get_running_loop()
    for attempt in range(2):
        if not pending or (attempt and deadline - loop.time() < 1.0):
            break
        msg = batch_message([(keys[i], texts[i], errors[i]) for i in pending])
        try:
            raw = await llm.complete(SYSTEM_PROMPT, msg, deadline)
            items = _parse_batch(raw, [keys[i] for i in pending])
        except llm.LLMError:
            if attempt == 0:
                raise
            break
        except (ValueError, TypeError, KeyError) as exc:
            for i in pending:
                errors[i] = f"invalid JSON output: {exc}"
            log.warning("compile attempt %d invalid JSON: %s", attempt + 1, exc)
            continue
        still = []
        for i in pending:
            obj = items.get(keys[i])
            if obj is None or isinstance(obj, Exception):
                errors[i] = f"no valid rule for key {keys[i]}: {obj}"
                still.append(i)
                continue
            errs = check_rule(texts[i], obj, outcomes[i])
            if not errs:
                try:
                    results[i] = _finalize(obj, outcomes[i])
                    continue
                except ValueError as exc:
                    errs = [str(exc)]
            log.warning("compile attempt %d failed checks (%s): %s", attempt + 1, keys[i], "; ".join(errs))
            best[i] = obj
            errors[i] = "; ".join(errs)
            still.append(i)
        pending = still
    for i in pending:
        if best[i] is None:
            results[i] = CompilationError(f"no valid translation ({errors[i]})")
            continue
        try:
            best[i]["when"] = _coerce_undefined(best[i]["when"])
            results[i] = _finalize(best[i], outcomes[i])
            log.warning("accepting best-effort translation for text sha=%s", text_key(texts[i])[:10])
        except ValueError as exc:
            results[i] = CompilationError(str(exc))
    return results


async def _run_batch(jobs: list[tuple[str, str]], deadline: float) -> None:
    try:
        results = await _llm_compile_many([t for _, t in jobs], deadline)
    except Exception as exc:  # noqa: BLE001 - LLM down: every job fails
        results = [CompilationError(f"LLM failed: {exc}")] * len(jobs)
    for (key, _), res in zip(jobs, results):
        fut = _INFLIGHT.pop(key, None)
        if isinstance(res, dict):
            _CACHE[key] = res
            if fut is not None and not fut.done():
                fut.set_result(res)
        elif fut is not None and not fut.done():
            fut.set_exception(res if isinstance(res, BaseException) else CompilationError(str(res)))


async def compile_many(texts: list[str], deadline: float | None = None) -> list[Any]:
    """Compiled rule (dict) or CompilationError per text. Uncached texts share one LLM request;
    a text already being compiled elsewhere is awaited, not compiled twice."""
    loop = asyncio.get_running_loop()
    if deadline is None:
        deadline = loop.time() + llm.settings().compile_budget_s
    futs: dict[str, asyncio.Future] = {}
    jobs: list[tuple[str, str]] = []
    for t in texts:
        k = text_key(t)
        if k in _CACHE or k in futs:
            continue
        if k in _INFLIGHT:
            futs[k] = _INFLIGHT[k]
            continue
        fut = loop.create_future()
        _INFLIGHT[k] = fut
        futs[k] = fut
        jobs.append((k, t))
    if jobs:
        if llm.available():
            loop.create_task(_run_batch(jobs, deadline))
        else:
            for k, _ in jobs:
                _INFLIGHT.pop(k, None)
                futs[k].set_exception(CompilationError("no LLM configured and text not cached"))
    out: list[Any] = []
    for t in texts:
        k = text_key(t)
        if k in _CACHE:
            out.append(_CACHE[k])
            continue
        try:
            out.append(await asyncio.wait_for(asyncio.shield(futs[k]), max(0.1, deadline - loop.time() + 0.2)))
        except asyncio.TimeoutError:
            out.append(CompilationError("compile timed out"))
        except CompilationError as exc:
            out.append(exc)
    return out


async def compile_text(text: str, deadline: float | None = None) -> dict:
    res = (await compile_many([text], deadline))[0]
    if isinstance(res, BaseException):
        raise res
    return res


async def compile_ruleset(rules: Any, budget_s: float | None = None) -> CompiledRuleset:
    if not isinstance(rules, dict):
        raise CompilationError("ruleset is not an object")
    default = rules.get("default") or {}
    enabled = [r for r in rules.get("rules") or [] if isinstance(r, dict) and r.get("enabled") is True]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (budget_s if budget_s is not None else llm.settings().compile_budget_s)
    results = await compile_many([str(r.get("text", "")) for r in enabled], deadline)
    compiled: list[CompiledRule] = []
    for r, res in zip(enabled, results):
        if isinstance(res, BaseException):
            raise CompilationError(f"rule {r.get('id')}: {res}")
        compiled.append(CompiledRule(id=r["id"], priority=r["priority"], when=res["when"],
                                     decision=res["decision"], reason=res["reason"],
                                     freeze=res["freeze"], stop=res["stop"]))
        log.info("rule %s compiled: %s", r.get("id"), json.dumps(compiled[-1].to_json(), ensure_ascii=False))
    ordered = sort_rules(compiled)
    return CompiledRuleset(
        version=str(rules.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=ordered,
        fact_names=echoed_facts(ordered),
    )
