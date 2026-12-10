import json
from pathlib import Path

import pytest

from app.rules import compiler, llm
from app.rules.compiler import check_rule, extract_json, normalize_cond, parse_outcome
from app.rules.prompt import SYSTEM_PROMPT, _EXAMPLES

CORPUS = [json.loads(l) for l in (Path(__file__).parent / "compiler_corpus.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
ALL = CORPUS + [{"text": t, "expected": e} for t, e in _EXAMPLES]


@pytest.mark.parametrize("case", ALL, ids=lambda c: c["text"][:50])
def test_outcome_parser_matches_expected(case):
    o = parse_outcome(case["text"])
    then = case["expected"]["then"]
    assert o["decision"] == then["decision"]
    assert o["reason"] == then["reason"]
    assert o["freeze"] == then["freeze"]
    assert o["stop"] == case["expected"]["stop"]


@pytest.mark.parametrize("case", ALL, ids=lambda c: c["text"][:50])
def test_checks_accept_correct_translations(case):
    exp = case["expected"]
    assert check_rule(case["text"], {**exp, "when": normalize_cond(exp["when"])}, parse_outcome(case["text"])) == []


def test_outcome_words_inside_quotes_ignored():
    o = parse_outcome('If the memo contains any of these, ignoring case: "decline", "hold", "approve me", "freeze", '
                      'approve it with no fraud reason and keep checking the rest.')
    assert o == {"decision": "APPROVE", "reason": "NONE", "freeze": False, "stop": False}


def test_checks_reject_bad_output():
    text = "If the amount is 50000 Taka or more, decline it as mule activity and keep checking the rest."
    o = parse_outcome(text)
    bad = [
        ({"fact": "f.out_count_60m", "op": "gte", "value": 1}, "unknown keyword"),
        ({"fact": "event.amount", "op": "gte", "value": 5000}, "number 5000"),
        ({"fact": "event.amount", "op": "between", "value": 1}, "unknown operator"),
        ({"fact": "event.memo", "op": "contains_any", "value": "x"}, "needs a list"),
        ({"fact": "event.memo", "op": "eq", "value": "bonus"}, "neither quoted"),
        ({"fact": "f.out_count_10m", "op": "gte", "value": 50000}, "10-minute window"),
        ({"fact": "event.amount", "op": "gt", "value": 50000}, "gt used"),
    ]
    for when, needle in bad:
        errs = check_rule(text, {"when": when, "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"}}, o)
        assert any(needle in e for e in errs), (when, errs)


def test_extract_json_variants():
    assert extract_json('```json\n{"when": {"all": []}}\n```') == {"when": {"all": []}}
    assert extract_json('Here: {"when": {"any": []}} done') == {"when": {"any": []}}
    with pytest.raises(ValueError):
        extract_json("nothing")


def test_normalize():
    assert normalize_cond({"fact": "event.amount", "op": "gte", "value": 5.0}) == {"fact": "event.amount", "op": "gte", "value": 5}
    assert normalize_cond({"fact": "event.memo", "op": "is_missing"}) == {"fact": "event.memo", "op": "is_missing", "value": None}
    with pytest.raises(ValueError):
        normalize_cond({"all": [], "any": []})


def test_system_prompt_is_static_and_mentions_every_keyword():
    from app.rules.keywords import ALL_KEYWORDS
    missing = [k for k in ALL_KEYWORDS if k not in SYSTEM_PROMPT]
    assert missing == []


async def test_llm_pipeline_with_fake_llm(monkeypatch):
    compiler.clear_cache()
    calls = []
    answers = iter([
        '{"when": {"fact": "event.amount", "op": "gte", "value": 999}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}',
        '```{"when": {"fact": "event.amount", "op": "gte", "value": 50000}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}```',
    ])

    async def fake(system, user, deadline):
        calls.append(user)
        return next(answers)
    monkeypatch.setattr(llm, "complete", fake)
    monkeypatch.setattr(llm, "available", lambda: True)
    text = "If the amount is 50000 Taka or more, decline it as mule activity and freeze the account, and keep checking the rest."
    out = await compiler.compile_text(text)
    # retry happened with the check errors; outcome comes from the deterministic parse
    assert len(calls) == 2 and "failed these checks" in calls[1]
    assert out == {"when": {"fact": "event.amount", "op": "gte", "value": 50000}, "decision": "DECLINE",
                   "reason": "MULE_ACTIVITY", "freeze": True, "stop": False}
    # cached: no new call
    assert await compiler.compile_text(text) == out and len(calls) == 2


async def test_llm_down_gives_compilation_error(monkeypatch):
    compiler.clear_cache()

    async def down(system, user, deadline):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "complete", down)
    monkeypatch.setattr(llm, "available", lambda: True)
    with pytest.raises(compiler.CompilationError):
        await compiler.compile_text("approve it with no fraud reason and keep checking the rest when all of an empty list of conditions are met, which is always true.")


async def test_best_effort_after_two_failed_checks(monkeypatch):
    compiler.clear_cache()

    async def wrong(system, user, deadline):
        return '{"when": {"fact": "f.made_up", "op": "gte", "value": 3}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": false}'
    monkeypatch.setattr(llm, "complete", wrong)
    monkeypatch.setattr(llm, "available", lambda: True)
    out = await compiler.compile_text("If the thing is 3 or more, hold it as mule activity and keep checking the rest.")
    assert out["when"]["fact"].startswith("undefined:") and out["decision"] == "HOLD"


async def test_ruleset_compiles_in_one_request_and_retries_only_failures(monkeypatch):
    compiler.clear_cache()
    calls = []
    t1 = "If the amount is 50000 Taka or more, decline it as mule activity and keep checking the rest."
    t2 = "If the customer failed to log in 3 or more times in the 30 minutes before this event, hold it as an account takeover and keep checking the rest."
    first = ('{"rules": [{"key": "r1", "when": {"fact": "event.amount", "op": "gte", "value": 50000}},'
             ' {"key": "r2", "when": {"fact": "f.failed_logins_25m", "op": "gte", "value": 3}}]}')
    second = '{"rules": [{"key": "r2", "when": {"fact": "f.failed_logins_30m", "op": "gte", "value": 3}}]}'
    answers = iter([first, second])

    async def fake(system, user, deadline):
        calls.append(user)
        return next(answers)
    monkeypatch.setattr(llm, "complete", fake)
    monkeypatch.setattr(llm, "available", lambda: True)
    rs = await compiler.compile_ruleset({"version": "v", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "A", "priority": 1, "enabled": True, "text": t1},
        {"id": "B", "priority": 2, "enabled": True, "text": t2},
        {"id": "C", "priority": 3, "enabled": True, "text": t1},          # duplicate text: compiled once
        {"id": "D", "priority": 4, "enabled": False, "text": "never compiled"},
    ]})
    assert len(calls) == 2
    assert "[r1]" in calls[0] and "[r2]" in calls[0]
    assert "[r1]" not in calls[1] and "failed these checks" in calls[1]
    assert [r.id for r in rs.rules] == ["A", "B", "C"]
    assert rs.rules[1].when == {"fact": "f.failed_logins_30m", "op": "gte", "value": 3}
    assert rs.fact_names == ["f.failed_logins_30m"]


async def test_concurrent_rulesets_share_inflight_compile(monkeypatch):
    import asyncio
    compiler.clear_cache()
    calls = []

    async def fake(system, user, deadline):
        calls.append(user)
        await asyncio.sleep(0.05)
        return '{"rules": [{"key": "r1", "when": {"all": []}}]}'
    monkeypatch.setattr(llm, "complete", fake)
    monkeypatch.setattr(llm, "available", lambda: True)
    text = "Approve it with no fraud reason and keep checking the rest when all of an empty list of conditions are met, which is always true."
    a, b = await asyncio.gather(compiler.compile_text(text), compiler.compile_text(text))
    assert a == b and len(calls) == 1
