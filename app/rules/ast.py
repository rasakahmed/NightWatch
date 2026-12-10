"""Compiled rule / ruleset types. Conditions stay as plain JSON-like dicts:

    {"fact": keyword, "op": operator, "value": v} | {"all": [...]} | {"any": [...]} | {"not": c}
"""
from __future__ import annotations

from dataclasses import dataclass, field

DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE")
OPERATORS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
LIST_OPERATORS = ("in", "not_in", "contains_any")
MAX_DEPTH = 5


@dataclass
class CompiledRule:
    id: str
    priority: int
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool

    def to_json(self) -> dict:
        return {"id": self.id, "when": self.when,
                "then": {"decision": self.decision, "reason": self.reason, "freeze": self.freeze},
                "stop": self.stop}


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule] = field(default_factory=list)   # enabled only, in evaluation order
    fact_names: list[str] = field(default_factory=list)       # facts echoed in responses


def iter_leaves(cond: dict):
    if not isinstance(cond, dict):
        return
    if "fact" in cond:
        yield cond
        return
    for key in ("all", "any"):
        if key in cond:
            for child in cond[key] or []:
                yield from iter_leaves(child)
            return
    if "not" in cond:
        yield from iter_leaves(cond["not"])


def depth(cond: dict) -> int:
    if not isinstance(cond, dict) or "fact" in cond:
        return 1
    for key in ("all", "any"):
        if key in cond:
            return 1 + max((depth(c) for c in cond[key] or []), default=0)
    if "not" in cond:
        return 1 + depth(cond["not"])
    return 1
