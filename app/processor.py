"""Processes ONE event, in seq order, against its session. Returns (status, body)."""
from __future__ import annotations

import asyncio
import logging

from app import responses as R
from app.errors import COMPILATION_FAILED
from app.features.engine import HistEvent
from app.ledger import apply_verdict, process_money
from app.rules import compiler, llm
from app.session import SessionState, default_ruleset
from app.timeutil import parse_ts
from app.validator import MONEY

log = logging.getLogger("nightwatch.processor")


LATE_RETRY_PAUSE_S = 3.0
LATE_RETRY_WINDOW_S = 600.0


async def _compile(s: SessionState, rules: dict, seq: int, budget_s: float | None = None) -> bool:
    s.rules_generation += 1
    gen = s.rules_generation
    try:
        s.ruleset = await compiler.compile_ruleset(rules, budget_s)
        return True
    except compiler.CompilationError as exc:
        log.warning("session=%s seq=%d ruleset compile failed: %s", s.session_id, seq, exc)
        # The answer stays 422, but later events are graded against the correct rules: keep trying in the
        # background and install the ruleset as soon as it compiles, unless a newer ruleset arrived meanwhile.
        s.late_compile_task = asyncio.get_running_loop().create_task(_late_compile(s, rules, seq, gen))
        return False


async def _late_compile(s: SessionState, rules: dict, seq: int, gen: int) -> None:
    loop = asyncio.get_running_loop()
    stop_at = loop.time() + LATE_RETRY_WINDOW_S
    while loop.time() < stop_at and s.rules_generation == gen and s.ended_at is None:
        await asyncio.sleep(LATE_RETRY_PAUSE_S)
        if s.rules_generation != gen:
            return
        try:
            ruleset = await compiler.compile_ruleset(rules, 10.0)
        except compiler.CompilationError as exc:
            log.warning("session=%s seq=%d late compile failed: %s", s.session_id, seq, str(exc)[:200])
            continue
        if s.rules_generation == gen:
            s.ruleset = ruleset
            log.info("session=%s seq=%d ruleset installed late", s.session_id, seq)
        return


async def process(s: SessionState, ev: dict) -> tuple[int, dict]:
    etype = ev["type"]
    seq = ev["seq"]
    ts = parse_ts(ev["ts"])
    status, body = 200, R.ack()

    if etype == "SESSION_START":
        if seq == s.next_seq and not s.history:  # the night's real start
            s.ruleset = default_ruleset(ev["config"]["rules"])
            # SESSION_START is always sent alone, so it may use a longer compile budget
            if not await _compile(s, ev["config"]["rules"], seq, llm.settings().start_compile_budget_s):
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
