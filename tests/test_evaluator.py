import pytest

from app.rules.ast import CompiledRule, CompiledRuleset
from app.rules.evaluator import MISSING, combine, echoed_facts, eval_cond, eval_leaf, evaluate, sort_rules


@pytest.mark.parametrize("op,fact,value,expected", [
    # eq / neq strict typing
    ("eq", 5, 5, True), ("eq", 5, 6, False), ("eq", True, 1, False), ("eq", 1, True, False),
    ("eq", "a", "a", True), ("eq", "a", "A", False), ("eq", "a ", "a", False), ("eq", "7000", 7000, False),
    ("eq", True, True, True), ("eq", False, False, True), ("eq", MISSING, None, False), ("eq", None, None, False),
    ("neq", 5, 6, True), ("neq", 5, 5, False), ("neq", 5, "5", False), ("neq", True, 1, False),
    ("neq", MISSING, 5, False), ("neq", "a", "b", True), ("neq", "", "x", True),
    # numeric
    ("gt", 5, 4, True), ("gt", 5, 5, False), ("gte", 5, 5, True), ("lt", 4, 5, True), ("lt", 5, 5, False),
    ("lte", 5, 5, True), ("gte", True, 0, False), ("gte", 1, True, False), ("gt", "9", 1, False),
    ("gte", MISSING, 0, False), ("lte", -5, -5, True), ("gt", 2**40, 2**33, True),
    # in / not_in
    ("in", "a", ["b", "a"], True), ("in", "a", [], False), ("in", 1, [True], False), ("in", True, [1], False),
    ("in", MISSING, ["a"], False), ("not_in", "a", ["b"], True), ("not_in", "a", [], True),
    ("not_in", "BD", ["BD"], False), ("not_in", MISSING, ["a"], False), ("not_in", 1, ["1"], True),
    ("in", 5, 5, False), ("not_in", 5, 5, False),
    # contains_any
    ("contains_any", "Invest BONUS now", ["bonus"], True), ("contains_any", "abc", ["X", "B"], True),
    ("contains_any", "abc", [], False), ("contains_any", "abc", [""], True), ("contains_any", "", [""], True),
    ("contains_any", 123, ["1"], False), ("contains_any", MISSING, [""], False),
    ("contains_any", "টাকা পাঠান", ["টাকা"], True), ("contains_any", "Café", ["café"], True),
    ("contains_any", "abc", "abc", False),
    # is_missing
    ("is_missing", MISSING, None, True), ("is_missing", None, 1, True), ("is_missing", "", None, False),
    ("is_missing", 0, None, False), ("is_missing", False, None, False),
])
def test_leaf(op, fact, value, expected):
    assert eval_leaf(op, fact, value) is expected


def test_groups_and_not():
    facts = {"a": 1, "b": "x"}
    look = lambda n: facts.get(n, MISSING)
    assert eval_cond({"all": []}, look) is True
    assert eval_cond({"any": []}, look) is False
    assert eval_cond({"not": {"fact": "zzz", "op": "neq", "value": 1}}, look) is True
    assert eval_cond({"not": {"all": [{"fact": "a", "op": "eq", "value": 1}, {"fact": "b", "op": "eq", "value": "x"}]}}, look) is False
    assert eval_cond({"any": [{"fact": "a", "op": "gt", "value": 5}, {"fact": "b", "op": "in", "value": ["x"]}]}, look) is True
    deep = {"not": {"not": {"all": [{"any": [{"fact": "a", "op": "eq", "value": 1}]}]}}}
    assert eval_cond(deep, look) is True


def R(rid, prio, decision="HOLD", reason="ACCOUNT_TAKEOVER", when=None, stop=False, freeze=False):
    return CompiledRule(rid, prio, when if when is not None else {"all": []}, decision, reason, freeze, stop)


def test_ordering_priority_then_id_codepoint():
    rules = sort_rules([R("b", 1), R("B", 1), R("a", 2), R("A10", 1), R("A9", 1)])
    assert [r.id for r in rules] == ["A10", "A9", "B", "b", "a"]


def test_stop_and_combination():
    rs = CompiledRuleset("v", "APPROVE", "NONE", sort_rules([
        R("r1", 1, "HOLD", "MULE_ACTIVITY"),
        R("r2", 2, "APPROVE", "NONE"),
        R("r3", 3, "DECLINE", "ACCOUNT_TAKEOVER", stop=True),
        R("r4", 4, "DECLINE", "CARD_TESTING"),
    ]))
    out = evaluate(rs, lambda n: MISSING)
    assert out.decision == "DECLINE"
    assert out.reason_codes == ["ACCOUNT_TAKEOVER"]
    assert [r.id for r in out.matched] == ["r1", "r2", "r3"]


def test_non_matching_stop_has_no_effect():
    never = {"any": []}
    rs = CompiledRuleset("v", "APPROVE", "NONE", sort_rules([R("r1", 1, "DECLINE", when=never, stop=True), R("r2", 2)]))
    out = evaluate(rs, lambda n: MISSING)
    assert [r.id for r in out.matched] == ["r2"] and out.decision == "HOLD"


def test_default_when_nothing_matches():
    rs = CompiledRuleset("v", "HOLD", "DORMANT_REACTIVATION", [R("r1", 1, when={"any": []})])
    out = evaluate(rs, lambda n: MISSING)
    assert (out.decision, out.reason_codes, out.matched) == ("HOLD", ["DORMANT_REACTIVATION"], [])


def test_combine_reasons():
    assert combine([R("a", 1, "APPROVE", "NONE")], "HOLD", "X") == ("APPROVE", ["NONE"])
    assert combine([R("a", 1, "APPROVE", "NONE"), R("b", 1, "HOLD", "CARD_TESTING"), R("c", 1, "HOLD", "CARD_TESTING")],
                   "APPROVE", "NONE") == ("HOLD", ["CARD_TESTING"])
    # Only reasons of rules whose decision is the winning one, in evaluation order, deduped.
    assert combine([R("a", 1, "HOLD", "MULE_ACTIVITY"), R("b", 2, "DECLINE", "CARD_TESTING"),
                    R("c", 3, "HOLD", "ACCOUNT_TAKEOVER"), R("d", 4, "DECLINE", "MULE_ACTIVITY"),
                    R("e", 5, "DECLINE", "CARD_TESTING")],
                   "APPROVE", "NONE") == ("DECLINE", ["CARD_TESTING", "MULE_ACTIVITY"])


def test_echoed_facts_order_and_filtering():
    rules = [
        R("r1", 1, when={"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                                 {"fact": "counterparty.is_new", "op": "eq", "value": True},
                                 {"any": [{"fact": "event.amount", "op": "gte", "value": 1},
                                          {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}),
        R("r2", 2, when={"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                                 {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                                 {"fact": "undefined:risk_score", "op": "gt", "value": 5},
                                 {"fact": "f.failed_logins_25m", "op": "gt", "value": 5}]}),
    ]
    assert echoed_facts(rules) == ["f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m", "f.failed_logins_45m"]
