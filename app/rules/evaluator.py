"""Strict condition semantics, rule ordering and the combination policy."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

from app.rules.ast import CompiledRule, CompiledRuleset, iter_leaves
from app.rules.keywords import is_echoed

MISSING = object()


def jtype(x: Any) -> str:
    if x is None or x is MISSING:
        return "null"
    if isinstance(x, bool):
        return "boolean"
    if isinstance(x, int):
        return "number"
    if isinstance(x, float):
        return "number"
    if isinstance(x, str):
        return "string"
    if isinstance(x, list):
        return "array"
    if isinstance(x, dict):
        return "object"
    return "unknown"


def _same(a: Any, b: Any) -> bool:
    return jtype(a) == jtype(b) and a == b


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(op: str, fact: Any, value: Any) -> bool:
    missing = fact is MISSING or fact is None
    if op == "is_missing":
        return missing
    if missing:
        return False
    ft = jtype(fact)
    if op == "eq":
        return _same(fact, value)
    if op == "neq":
        return ft == jtype(value) and fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if ft != "number" or jtype(value) != "number":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same(fact, v) for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if ft != "string" or not isinstance(value, list):
            return False
        f = _norm(fact)
        return any(isinstance(v, str) and _norm(v) in f for v in value)
    return False


def eval_cond(cond: Any, lookup: Callable[[str], Any]) -> bool:
    if not isinstance(cond, dict):
        return False
    if "fact" in cond:
        return eval_leaf(cond.get("op"), lookup(cond["fact"]), cond.get("value"))
    if "all" in cond:
        return all(eval_cond(c, lookup) for c in cond["all"] or [])
    if "any" in cond:
        return any(eval_cond(c, lookup) for c in cond["any"] or [])
    if "not" in cond:
        return not eval_cond(cond["not"], lookup)
    return False


def sort_rules(rules: list[CompiledRule]) -> list[CompiledRule]:
    return sorted(rules, key=lambda r: (r.priority, r.id))


def echoed_facts(rules: list[CompiledRule]) -> list[str]:
    """Built-in facts and features read by any enabled rule, in evaluation/first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for rule in rules:
        for leaf in iter_leaves(rule.when):
            name = leaf.get("fact")
            if isinstance(name, str) and is_echoed(name) and name not in seen:
                seen.add(name)
                out.append(name)
    return out


# ---- combination policy (the spec is silent when several rules match) ----------------------
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
COMBINATION_POLICY = "most_severe"   # alternatives: "first_match"


def combine(matched: list[CompiledRule], default_decision: str, default_reason: str) -> tuple[str, list[str]]:
    if not matched:
        return default_decision, [default_reason]
    if COMBINATION_POLICY == "first_match":
        decision = matched[0].decision
    else:
        decision = max((r.decision for r in matched), key=lambda d: SEVERITY[d])
    # Clarified: reason_codes come only from matched rules whose decision is the winning one.
    reasons: list[str] = []
    for r in matched:
        if r.decision == decision and r.reason not in reasons:
            reasons.append(r.reason)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons = [x for x in reasons if x != "NONE"]
    return decision, reasons


@dataclass
class Evaluation:
    decision: str
    reason_codes: list[str]
    matched: list[CompiledRule]


def evaluate(ruleset: CompiledRuleset, lookup: Callable[[str], Any]) -> Evaluation:
    matched: list[CompiledRule] = []
    for rule in ruleset.rules:
        if eval_cond(rule.when, lookup):
            matched.append(rule)
            if rule.stop:
                break
    decision, reasons = combine(matched, ruleset.default_decision, ruleset.default_reason)
    return Evaluation(decision, reasons, matched)
