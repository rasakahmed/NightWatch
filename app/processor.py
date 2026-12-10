"""Processes ONE event, in seq order, against its session. Returns (status, body)."""
from __future__ import annotations

import logging

from app import responses as R
from app.errors import COMPILATION_FAILED
from app.features.engine import HistEvent
from app.ledger import apply_verdict, process_money
from app.rules import compiler
from app.session import SessionState, default_ruleset
from app.timeutil import parse_ts
from app.validator import MONEY

log = logging.getLogger("nightwatch.processor")


async def _compile(s: SessionState, rules: dict, seq: int) -> bool:
    try:
        s.ruleset = await compiler.compile_ruleset(rules)
        return True
    except compiler.CompilationError as exc:
        log.warning("session=%s seq=%d ruleset compile failed: %s", s.session_id, seq, exc)
        return False


async def process(s: SessionState, ev: dict) -> tuple[int, dict]:
    etype = ev["type"]
    seq = ev["seq"]
    ts = parse_ts(ev["ts"])
    status, body = 200, R.ack()

    if etype == "SESSION_START":
        if seq == s.next_seq and not s.history:  # the night's real start
            s.ruleset = default_ruleset(ev["config"]["rules"])
            if not await _compile(s, ev["config"]["rules"], seq):
                status, body = 422, {"error": COMPILATION_FAILED}
    elif etype == "RULES_UPDATE":
        if not await _compile(s, ev["rules"], seq):
            status, body = 422, {"error": COMPILATION_FAILED}
    elif etype == "ANALYST_VERDICT":
        apply_verdict(s, ev)
    elif etype in MONEY:
        body = process_money(s, ev, etype, ts)

    s.history.append(HistEvent(seq=seq, type=etype, ts=ts, event=ev))
    s.events_by_seq[seq] = ev
    return status, body
