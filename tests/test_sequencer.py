import asyncio
import time

from app.rules import compiler
from tests.conftest import CUSTOMER, cond_rule, ev, post, rule, sid, start_event, transfer

GAP_MS = 300


async def started(client, **kw):
    s = sid()
    st, body = await post(client, start_event(s, gap_ms=GAP_MS, **kw))
    assert st == 200, body
    return s


def swap(s, seq, minute=None):
    return ev(s, seq, "SIM_SWAP", minute if minute is not None else seq, customer=CUSTOMER)


async def test_out_of_order_pair_processed_in_order(client):
    s = await started(client, balance=100)
    # seq 3 (spend 100) arrives first, then seq 2 (credit 50): in order 2 then 3 -> 150-100 = 50
    t3 = asyncio.create_task(post(client, transfer(s, 3, 3, 100)))
    await asyncio.sleep(0.05)
    assert not t3.done()
    st2, b2 = await post(client, ev(s, 2, "SALARY_CREDIT", 2, customer=CUSTOMER, account_id="A-1", amount=50, source="x"))
    st3, b3 = await t3
    assert b2["balance_after"] == 150
    assert b3["decision"] == "APPROVE" and b3["balance_after"] == 50


async def test_missing_seq_given_up_then_stale(client):
    s = await started(client)
    t0 = time.perf_counter()
    st, body = await post(client, swap(s, 3))
    elapsed = time.perf_counter() - t0
    assert st == 200 and body["decision"] == "ACK"
    assert GAP_MS / 1000 * 0.9 <= elapsed < GAP_MS / 1000 + 0.5
    assert await post(client, swap(s, 2)) == (409, {"error": "STALE_SEQ"})
    # seq 4 flows immediately
    assert (await post(client, swap(s, 4)))[0] == 200


async def test_two_consecutive_missing_given_up_together(client):
    s = await started(client)
    t0 = time.perf_counter()
    st, _ = await post(client, swap(s, 4))
    elapsed = time.perf_counter() - t0
    assert st == 200
    assert elapsed < 2 * GAP_MS / 1000
    assert (await post(client, swap(s, 2)))[0] == 409
    assert (await post(client, swap(s, 3)))[0] == 409


async def test_gap_fills_before_timer(client):
    s = await started(client)
    t4 = asyncio.create_task(post(client, swap(s, 4)))
    t3 = asyncio.create_task(post(client, swap(s, 3)))
    await asyncio.sleep(0.02)
    t0 = time.perf_counter()
    await post(client, swap(s, 2))
    assert (await t3)[0] == 200 and (await t4)[0] == 200
    assert time.perf_counter() - t0 < 0.1


async def test_new_gap_gets_fresh_timer(client):
    s = await started(client)
    t3 = asyncio.create_task(post(client, swap(s, 3)))
    t5 = asyncio.create_task(post(client, swap(s, 5)))
    await asyncio.sleep(GAP_MS / 1000 * 0.6)
    await post(client, swap(s, 2))      # fills gap 2, 3 drains, new gap at 4
    assert (await t3)[0] == 200
    t0 = time.perf_counter()
    assert (await t5)[0] == 200
    assert time.perf_counter() - t0 >= GAP_MS / 1000 * 0.8   # waited a full fresh timeout for 4
    assert (await post(client, swap(s, 4)))[0] == 409


async def test_duplicate_while_pending_shares_result(client):
    s = await started(client, balance=1000)
    e = transfer(s, 3, 3, 600)
    a = asyncio.create_task(post(client, e))
    dup = dict(e, received_at="2026-12-10T23:59:59+06:00")
    b = asyncio.create_task(post(client, dup))
    await asyncio.sleep(0.02)
    await post(client, swap(s, 2))
    ra, rb = await a, await b
    assert ra == rb and ra[1]["balance_after"] == 400


async def test_duplicate_returns_original_even_after_rules_update(client):
    hold_all = rule("R-H", cond_rule({"all": []}, "HOLD"))
    s = await started(client)
    first = await post(client, transfer(s, 2, 2, 100))
    assert first[1]["decision"] == "APPROVE"
    upd = ev(s, 3, "RULES_UPDATE", 3, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"},
                                             "rules": [hold_all]})
    assert (await post(client, upd))[0] == 200
    assert await post(client, transfer(s, 2, 2, 100)) == first
    held = await post(client, transfer(s, 4, 4, 100))
    assert held[1]["decision"] == "HOLD"


async def test_payload_mismatch(client):
    s = await started(client)
    await post(client, transfer(s, 2, 2, 100))
    assert await post(client, transfer(s, 2, 2, 101)) == (409, {"error": "PAYLOAD_MISMATCH"})
    # pending slot too
    t = asyncio.create_task(post(client, swap(s, 4)))
    await asyncio.sleep(0.01)
    other = swap(s, 4)
    other["customer"] = {**CUSTOMER, "id": "C-2"}
    assert await post(client, other) == (409, {"error": "PAYLOAD_MISMATCH"})
    await post(client, swap(s, 3))
    assert (await t)[0] == 200


async def test_type_strict_fingerprint(client):
    s = await started(client)
    a = ev(s, 2, "LOGIN", 2, customer=CUSTOMER, device_id="D", geo="G", success=True, extra=1)
    await post(client, a)
    b = dict(a, extra=True)
    assert await post(client, b) == (409, {"error": "PAYLOAD_MISMATCH"})
    assert (await post(client, dict(a, received_at="2026-12-11T01:00:00+06:00")))[0] == 200


async def test_session_start_duplicate_and_mismatch(client):
    s = sid()
    e = start_event(s)
    assert (await post(client, e))[0] == 200
    assert (await post(client, dict(e, received_at="2026-12-10T22:00:05+06:00")))[0] == 200
    other = start_event(s, balance=5)
    assert await post(client, other) == (409, {"error": "PAYLOAD_MISMATCH"})


async def test_422_takes_turn_and_duplicates_repeat(client):
    s = await started(client)
    upd = ev(s, 2, "RULES_UPDATE", 2, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"},
                                             "rules": [{"id": "R-X", "priority": 1, "enabled": True,
                                                        "text": "an uncached text nobody can compile"}]})
    orig = compiler.compile_many

    async def failing(texts, *a):
        return [compiler.CompilationError("boom") for _ in texts]
    compiler.compile_many = failing
    try:
        assert await post(client, upd) == (422, {"error": "COMPILATION_FAILED"})
    finally:
        compiler.compile_many = orig
    assert await post(client, upd) == (422, {"error": "COMPILATION_FAILED"})
    assert (await post(client, swap(s, 3)))[0] == 200


async def test_failed_session_start_uses_default(client):
    s = sid()
    e = start_event(s, rules=[{"id": "R-X", "priority": 1, "enabled": True, "text": "never seeded text"}],
                    default=("HOLD", "MULE_ACTIVITY"))
    orig = compiler.compile_many

    async def failing(texts, *a):
        return [compiler.CompilationError("boom") for _ in texts]
    compiler.compile_many = failing
    try:
        assert await post(client, e) == (422, {"error": "COMPILATION_FAILED"})
    finally:
        compiler.compile_many = orig
    st, body = await post(client, transfer(s, 2, 2, 100))
    assert st == 200 and body["decision"] == "HOLD" and body["reason_codes"] == ["MULE_ACTIVITY"]
    assert body["matched_rules"] == [] and body["facts"] == {}


async def test_400_then_valid_same_seq_while_buffered(client):
    s = await started(client)
    bad = swap(s, 2)
    bad["customer"] = None
    assert (await post(client, bad))[0] == 400
    assert (await post(client, swap(s, 2)))[0] == 200


async def test_late_events_while_slow_compile_are_not_a_gap(client):
    s = await started(client)
    text = "slow rule text"
    compiler.seed(text, cond_rule({"all": []}, "DECLINE"))
    orig = compiler.compile_many

    async def slow(t, *a):
        await asyncio.sleep(GAP_MS / 1000 * 2)
        return await orig(t, *a)
    compiler.compile_many = slow
    try:
        upd = ev(s, 2, "RULES_UPDATE", 2, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"},
                                                 "rules": [{"id": "R-D", "priority": 1, "enabled": True, "text": text}]})
        tu = asyncio.create_task(post(client, upd))
        await asyncio.sleep(0.02)
        st, body = await post(client, transfer(s, 3, 3, 100))
    finally:
        compiler.compile_many = orig
    assert (await tu)[0] == 200
    assert body["decision"] == "DECLINE"


async def test_burst_same_account_sequential_result(client):
    s = await started(client, balance=1000)
    events = [transfer(s, i, i, 100) for i in range(2, 32)]
    import random
    random.Random(7).shuffle(events)
    results = await asyncio.gather(*(post(client, e) for e in events))
    by_seq = {e["seq"]: r for e, r in zip(events, results)}
    for k in range(2, 12):
        assert by_seq[k][1]["decision"] == "APPROVE"
        assert by_seq[k][1]["balance_after"] == 1000 - 100 * (k - 1)
    for k in range(12, 32):
        assert by_seq[k][1]["reason_codes"] == ["INSUFFICIENT_FUNDS"] and by_seq[k][1]["balance_after"] == 0


async def test_sessions_isolated(client):
    a = await started(client, balance=500, rules=[rule("R-D", cond_rule({"all": []}, "DECLINE", freeze=True))])
    b = await started(client, balance=900)
    ra = await post(client, transfer(a, 2, 2, 100))
    rb = await post(client, transfer(b, 2, 2, 100))
    assert ra[1]["decision"] == "DECLINE" and ra[1]["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert rb[1]["decision"] == "APPROVE" and rb[1]["balance_after"] == 800
    rb2 = await post(client, transfer(b, 3, 3, 100))
    assert rb2[1]["decision"] == "APPROVE" and rb2[1]["balance_after"] == 700


async def test_failed_ruleset_is_installed_late_when_llm_recovers(client):
    from app import processor
    s = await started(client)
    text = "late rule text"
    compiler.seed(text, cond_rule({"all": []}, "DECLINE", "MULE_ACTIVITY"))
    orig = compiler.compile_many
    state = {"fail": True}

    async def flaky(texts, *a):
        if state["fail"]:
            return [compiler.CompilationError("503") for _ in texts]
        return await orig(texts, *a)
    compiler.compile_many = flaky
    old_pause = processor.LATE_RETRY_PAUSE_S
    processor.LATE_RETRY_PAUSE_S = 0.05
    try:
        upd = ev(s, 2, "RULES_UPDATE", 2, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"},
                                                 "rules": [{"id": "R-L", "priority": 1, "enabled": True, "text": text}]})
        assert await post(client, upd) == (422, {"error": "COMPILATION_FAILED"})
        st, body = await post(client, transfer(s, 3, 3, 100))
        assert body["decision"] == "APPROVE"            # still the previous (empty) ruleset
        state["fail"] = False
        await asyncio.sleep(0.2)
        st, body = await post(client, transfer(s, 4, 4, 100))
        assert body["decision"] == "DECLINE" and body["matched_rules"] == ["R-L"]
        assert await post(client, upd) == (422, {"error": "COMPILATION_FAILED"})   # duplicate keeps its answer
    finally:
        compiler.compile_many = orig
        processor.LATE_RETRY_PAUSE_S = old_pause


async def test_late_compile_abandoned_when_newer_ruleset_arrives(client):
    from app import processor
    s = await started(client)
    text = "stale late rule"
    compiler.seed(text, cond_rule({"all": []}, "DECLINE", "MULE_ACTIVITY"))
    orig = compiler.compile_many
    state = {"fail": True}

    async def flaky(texts, *a):
        if state["fail"] and text in texts:
            return [compiler.CompilationError("503") for _ in texts]
        return await orig(texts, *a)
    compiler.compile_many = flaky
    old_pause = processor.LATE_RETRY_PAUSE_S
    processor.LATE_RETRY_PAUSE_S = 0.1
    try:
        upd = ev(s, 2, "RULES_UPDATE", 2, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"},
                                                 "rules": [{"id": "R-OLD", "priority": 1, "enabled": True, "text": text}]})
        assert (await post(client, upd))[0] == 422
        newer = ev(s, 3, "RULES_UPDATE", 3, rules={"version": "3", "default": {"decision": "HOLD", "reason": "NONE"}, "rules": []})
        assert (await post(client, newer))[0] == 200
        state["fail"] = False
        await asyncio.sleep(0.3)
        _, body = await post(client, transfer(s, 4, 4, 100))
        assert body["decision"] == "HOLD" and body["matched_rules"] == []
    finally:
        compiler.compile_many = orig
        processor.LATE_RETRY_PAUSE_S = old_pause
