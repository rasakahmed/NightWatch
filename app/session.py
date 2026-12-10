"""Per-night state. Everything lives in memory of the single process."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.features.engine import HistEvent
from app.rules.ast import CompiledRuleset


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_receiver: str | None
    status: str = "OPEN"   # OPEN | RELEASED | CAPTURED


@dataclass
class Slot:
    seq: int
    fingerprint: str
    event: dict
    future: asyncio.Future
    done: bool = False
    status: int = 0
    body: dict | None = None


@dataclass
class SessionState:
    session_id: str
    config: dict
    gap_timeout_s: float
    hold_capacity: int
    accounts: set[str]
    available: dict[str, int]
    ruleset: CompiledRuleset
    frozen: set[str] = field(default_factory=set)
    holds: dict[int, Hold] = field(default_factory=dict)
    holds_used: dict[tuple, int] = field(default_factory=dict)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    history: list[HistEvent] = field(default_factory=list)
    events_by_seq: dict[int, dict] = field(default_factory=dict)
    # sequencer
    next_seq: int = 1
    slots: dict[int, Slot] = field(default_factory=dict)
    given_up: set[int] = field(default_factory=set)
    draining: bool = False
    drain_task: asyncio.Task | None = None
    gap_task: asyncio.Task | None = None
    gap_blocked_on: int | None = None
    ended_at: float | None = None
    cleanup_task: asyncio.Task | None = None
    rules_generation: int = 0                 # bumped by every SESSION_START / RULES_UPDATE processed
    late_compile_task: asyncio.Task | None = None


def default_ruleset(rules: Any) -> CompiledRuleset:
    """A ruleset with no rules: only the default outcome (used before/without compilation)."""
    default = rules.get("default") if isinstance(rules, dict) else None
    default = default if isinstance(default, dict) else {}
    return CompiledRuleset(
        version=str(rules.get("version", "")) if isinstance(rules, dict) else "",
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
    )


def new_session(event: dict) -> SessionState:
    cfg = event["config"]
    accounts = cfg["accounts"]
    available: dict[str, int] = {}
    for acc in accounts:
        available[acc["account_id"]] = acc["balance"]
    return SessionState(
        session_id=event["session_id"],
        config=cfg,
        gap_timeout_s=cfg["gap_timeout_ms"] / 1000.0,
        hold_capacity=cfg["hold_capacity_per_hour"],
        accounts=set(available),
        available=available,
        ruleset=default_ruleset(cfg["rules"]),
        next_seq=event["seq"],
    )
