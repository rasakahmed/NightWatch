"""Per-session ordering: buffering, gap timeout, duplicates and stale seqs.

asyncio is single-threaded, so state changes between two `await`s are atomic. One drainer task
per session processes events strictly in seq order; request handlers only wait on futures, so a
client disconnect can never interrupt processing.
"""
from __future__ import annotations

import asyncio
import json
import logging

from app import processor
from app import responses as R
from app.errors import PAYLOAD_MISMATCH, STALE_SEQ, ApiError
from app.session import SessionState, Slot, new_session
from app.validator import MONEY

log = logging.getLogger("nightwatch.sequencer")

SESSIONS: dict[str, SessionState] = {}
SAFETY_TIMEOUT_S = 7.5
CLEANUP_AFTER_S = 3600.0


def get_session(session_id: str) -> SessionState | None:
    return SESSIONS.get(session_id)


def fingerprint(ev: dict) -> str:
    stripped = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(stripped, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


async def submit(ev: dict) -> tuple[int, dict]:
    """Place a validated event in its night and wait for its (status, body)."""
    sid, seq = ev["session_id"], ev["seq"]
    fp = fingerprint(ev)
    s = SESSIONS.get(sid)
    if s is None:  # validator guarantees this is a SESSION_START
        s = new_session(ev)
        SESSIONS[sid] = s

    slot = s.slots.get(seq)
    if slot is not None:
        if slot.fingerprint != fp:
            raise ApiError(409, PAYLOAD_MISMATCH)
        return await _wait(s, slot)
    if seq in s.given_up or seq < s.next_seq:
        raise ApiError(409, STALE_SEQ)

    slot = Slot(seq=seq, fingerprint=fp, event=ev, future=asyncio.get_running_loop().create_future())
    s.slots[seq] = slot
    kick(s)
    return await _wait(s, slot)


async def _wait(s: SessionState, slot: Slot) -> tuple[int, dict]:
    if slot.done:
        return slot.status, slot.body
    try:
        return await asyncio.wait_for(asyncio.shield(slot.future), SAFETY_TIMEOUT_S)
    except asyncio.TimeoutError:
        log.error("SAFETY TIMEOUT session=%s seq=%d next_seq=%d draining=%s",
                  s.session_id, slot.seq, s.next_seq, s.draining)
        return _placeholder(s, slot.event)


def _placeholder(s: SessionState, ev: dict) -> tuple[int, dict]:
    if ev.get("type") in MONEY:
        bal = s.available.get(ev.get("account_id"), 0)
        return 200, R.money("APPROVE", ["NONE"], [], [], bal, "Placeholder: event still pending.")
    return 200, R.ack()


def kick(s: SessionState) -> None:
    if s.draining:
        return
    s.draining = True
    s.drain_task = asyncio.get_running_loop().create_task(_drain(s))


async def _drain(s: SessionState) -> None:
    try:
        while True:
            slot = s.slots.get(s.next_seq)
            if slot is None or slot.done:
                break
            try:
                status, body = await processor.process(s, slot.event)
            except Exception:  # never leave a slot unanswered
                log.exception("processing failed session=%s seq=%d", s.session_id, slot.seq)
                status, body = _placeholder(s, slot.event)
            slot.status, slot.body, slot.done = status, body, True
            if not slot.future.done():
                slot.future.set_result((status, body))
            s.next_seq += 1
            if slot.event.get("type") == "SESSION_END":
                _schedule_cleanup(s)
    finally:
        s.draining = False
        _manage_gap_timer(s)


def _has_gap(s: SessionState) -> bool:
    if s.next_seq in s.slots:
        return False
    return any(k > s.next_seq and not sl.done for k, sl in s.slots.items())


def _manage_gap_timer(s: SessionState) -> None:
    if not _has_gap(s):
        _cancel_gap(s)
        return
    if s.gap_task is not None and not s.gap_task.done() and s.gap_blocked_on == s.next_seq:
        return
    _cancel_gap(s)
    s.gap_blocked_on = s.next_seq
    s.gap_task = asyncio.get_running_loop().create_task(_gap_fire(s, s.next_seq))


def _cancel_gap(s: SessionState) -> None:
    if s.gap_task is not None and not s.gap_task.done():
        s.gap_task.cancel()
    s.gap_task = None
    s.gap_blocked_on = None


async def _gap_fire(s: SessionState, blocked: int) -> None:
    await asyncio.sleep(s.gap_timeout_s)
    if s.next_seq != blocked or blocked in s.slots or s.draining:
        return
    pending = [k for k, sl in s.slots.items() if k > blocked and not sl.done]
    if not pending:
        return
    first = min(pending)
    s.given_up.update(range(blocked, first))
    log.info("session=%s gave up seqs %d..%d", s.session_id, blocked, first - 1)
    s.next_seq = first
    s.gap_task = None
    s.gap_blocked_on = None
    kick(s)


def _schedule_cleanup(s: SessionState) -> None:
    loop = asyncio.get_running_loop()
    s.ended_at = loop.time()
    if s.cleanup_task is None:
        s.cleanup_task = loop.create_task(_cleanup(s))


async def _cleanup(s: SessionState) -> None:
    await asyncio.sleep(CLEANUP_AFTER_S)
    _cancel_gap(s)
    if SESSIONS.get(s.session_id) is s:
        del SESSIONS[s.session_id]


def reset() -> None:
    """Drop every session (tests)."""
    for s in SESSIONS.values():
        _cancel_gap(s)
        if s.late_compile_task is not None:
            s.late_compile_task.cancel()
        if s.cleanup_task is not None:
            s.cleanup_task.cancel()
    SESSIONS.clear()
