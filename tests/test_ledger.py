from tests.conftest import CUSTOMER, CUSTOMER2, cond_rule, ev, post, rule, sid, start_event, transfer

ALWAYS = {"all": []}


async def night(client, rules=(), **kw):
    s = sid()
    st, body = await post(client, start_event(s, rules=list(rules), **kw))
    assert st == 200, body
    return s


def verdict(s, seq, minute, ref, v):
    return ev(s, seq, "ANALYST_VERDICT", minute, ref_seq=ref, verdict=v)


def credit(s, seq, minute, amount, account="A-1"):
    return ev(s, seq, "SALARY_CREDIT", minute, customer=CUSTOMER, account_id=account, amount=amount, source="ACME")


def card(s, seq, minute, amount, account="A-1"):
    return ev(s, seq, "CARD_TXN", minute, customer=CUSTOMER, account_id=account, amount=amount, card_id="K",
              merchant={"id": "M", "category": "G", "country": "BD"}, entry_mode="ONLINE")


async def test_approve_hold_decline_balances(client):
    big_hold = rule("R-H", cond_rule({"fact": "event.amount", "op": "gte", "value": 1000}, "HOLD"), priority=2)
    huge_decl = rule("R-D", cond_rule({"fact": "event.amount", "op": "gte", "value": 5000}, "DECLINE", "MULE_ACTIVITY"), priority=1)
    s = await night(client, [big_hold, huge_decl], balance=80000)
    _, a = await post(client, transfer(s, 2, 1, 100))
    assert (a["decision"], a["balance_after"], a["reason_codes"], a["facts"]) == ("APPROVE", 79900, ["NONE"], {})
    _, h = await post(client, transfer(s, 3, 2, 2000))
    assert (h["decision"], h["balance_after"], h["matched_rules"]) == ("HOLD", 77900, ["R-H"])
    _, d = await post(client, transfer(s, 4, 3, 6000))
    assert (d["decision"], d["reason_codes"], d["matched_rules"], d["balance_after"]) == \
        ("DECLINE", ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"], ["R-D", "R-H"], 77900)
    assert d["actions"] == []


async def test_insufficient_funds_and_money_in(client):
    s = await night(client, [rule("R-H", cond_rule(ALWAYS, "HOLD"))], balance=100)
    _, b = await post(client, transfer(s, 2, 1, 101))
    assert b == {**b, "decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                 "actions": [], "balance_after": 100}
    assert "facts" not in b
    _, c = await post(client, credit(s, 3, 2, 1))
    assert (c["decision"], c["reason_codes"], c["balance_after"]) == ("APPROVE", ["NONE"], 101)
    assert "facts" not in c and c["matched_rules"] == []
    _, d = await post(client, transfer(s, 4, 3, 101))
    assert d["decision"] == "HOLD" and d["balance_after"] == 0


async def test_freeze_then_declines_and_money_in_still_credited(client):
    s = await night(client, [rule("R-F", cond_rule({"fact": "event.amount", "op": "gte", "value": 500}, "DECLINE", freeze=True))])
    _, f = await post(client, transfer(s, 2, 1, 500))
    assert f["actions"] == [{"type": "FREEZE", "account_id": "A-1"}] and f["decision"] == "DECLINE"
    _, x = await post(client, transfer(s, 3, 2, 1))
    assert (x["decision"], x["reason_codes"], x["actions"]) == ("DECLINE", ["ACCOUNT_FROZEN"], [])
    _, c = await post(client, credit(s, 4, 3, 50))
    assert c["decision"] == "APPROVE" and c["balance_after"] == 100050
    _, other = await post(client, transfer(s, 5, 4, 1, account="A-2", customer=CUSTOMER2))
    assert other["decision"] == "APPROVE"


async def test_freeze_only_from_decline_rule_when_final_decline(client):
    # freeze flag on matched DECLINE rule, final decision DECLINE
    rules = [rule("R-1", cond_rule(ALWAYS, "HOLD", freeze=True), priority=1),
             rule("R-2", cond_rule(ALWAYS, "DECLINE", freeze=False), priority=2)]
    s = await night(client, rules)
    _, b = await post(client, transfer(s, 2, 1, 5))
    assert b["decision"] == "DECLINE" and b["actions"] == []


async def test_internal_transfer_approve_and_hold(client):
    s = await night(client, [rule("R-H", cond_rule({"fact": "event.amount", "op": "gte", "value": 1000}, "HOLD"))], balance=5000)
    _, a = await post(client, transfer(s, 2, 1, 100, rail="INTERNAL", payee="A-2"))
    assert a["balance_after"] == 4900
    _, c = await post(client, credit(s, 3, 2, 1, account="A-2"))
    assert c["balance_after"] == 5101
    _, h = await post(client, transfer(s, 4, 3, 1000, rail="INTERNAL", payee="A-2"))
    assert h["decision"] == "HOLD" and h["balance_after"] == 3900
    _, c = await post(client, credit(s, 5, 4, 1, account="A-2"))
    assert c["balance_after"] == 5102          # not credited while held
    await post(client, verdict(s, 6, 5, 4, "LEGIT"))
    _, c = await post(client, credit(s, 7, 6, 1, account="A-2"))
    assert c["balance_after"] == 6103
    _, c1 = await post(client, credit(s, 8, 7, 1))
    assert c1["balance_after"] == 3901         # captured: stays debited


async def test_fraud_verdict_releases_and_repeat_changes_nothing(client):
    s = await night(client, [rule("R-H", cond_rule(ALWAYS, "HOLD"))], balance=1000)
    _, h = await post(client, transfer(s, 2, 1, 400))
    assert h["balance_after"] == 600
    assert (await post(client, verdict(s, 3, 2, 2, "FRAUD")))[1]["decision"] == "ACK"
    _, c = await post(client, credit(s, 4, 3, 0 + 1))
    assert c["balance_after"] == 1001
    await post(client, verdict(s, 5, 4, 2, "FRAUD"))
    await post(client, verdict(s, 6, 5, 2, "LEGIT"))
    _, c = await post(client, credit(s, 7, 6, 1))
    assert c["balance_after"] == 1002


async def test_verdict_on_non_hold_future_and_unknown(client):
    s = await night(client, balance=1000)
    await post(client, transfer(s, 2, 1, 100))                 # approved
    await post(client, verdict(s, 3, 2, 2, "FRAUD"))          # not a hold: no money effect
    await post(client, verdict(s, 4, 3, 99, "LEGIT"))         # never processed / future
    await post(client, verdict(s, 5, 4, 1, "FRAUD"))          # not a money event
    _, c = await post(client, credit(s, 6, 5, 1))
    assert c["balance_after"] == 901


async def test_verdict_for_future_seq_hold_has_no_effect_later(client):
    s = await night(client, [rule("R-H", cond_rule(ALWAYS, "HOLD"))], balance=1000)
    await post(client, verdict(s, 2, 1, 3, "FRAUD"))          # refers to seq 3 which is in the future
    _, h = await post(client, transfer(s, 3, 2, 100))
    assert h["decision"] == "HOLD" and h["balance_after"] == 900
    _, c = await post(client, credit(s, 4, 3, 1))
    assert c["balance_after"] == 901


async def test_confirmed_fraud_after_fraud_on_approved_transfer(client):
    cf = rule("R-CF", cond_rule({"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, "DECLINE", "MULE_ACTIVITY"))
    s = await night(client, [cf], balance=1000)
    _, a = await post(client, transfer(s, 2, 1, 100, payee="X-BAD"))
    assert a["decision"] == "APPROVE" and a["facts"] == {"counterparty.confirmed_fraud": False}
    await post(client, verdict(s, 3, 2, 2, "FRAUD"))
    _, d = await post(client, transfer(s, 4, 3, 100, payee="X-BAD", account="A-2", customer=CUSTOMER2))
    assert d["decision"] == "DECLINE" and d["facts"] == {"counterparty.confirmed_fraud": True}
    _, c = await post(client, card(s, 5, 4, 10))
    assert c["facts"] == {"counterparty.confirmed_fraud": None}
    # the approved transfer stays debited (FRAUD on a non-hold has no money effect)
    _, x = await post(client, credit(s, 6, 5, 0 + 1))
    assert x["balance_after"] == 1000 - 100 - 10 + 1


async def test_hold_capacity_exhaustion_and_hour_boundary(client):
    s = await night(client, [rule("R-H", cond_rule(ALWAYS, "HOLD"))], capacity=2)
    # 23:57, 23:58 use capacity; 23:59 exceeds; 00:00 next day is a new hour
    r1 = (await post(client, transfer(s, 2, 117, 10)))[1]
    r2 = (await post(client, transfer(s, 3, 118, 10)))[1]
    r3 = (await post(client, transfer(s, 4, 119, 10)))[1]
    r4 = (await post(client, transfer(s, 5, 120, 10)))[1]
    assert [r["decision"] for r in (r1, r2, r3, r4)] == ["HOLD", "HOLD", "APPROVE", "HOLD"]
    assert r3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and r3["matched_rules"] == ["R-H"]
    assert r3["balance_after"] == 100000 - 30
    # resolving a hold does not give capacity back
    await post(client, verdict(s, 6, 121, 5, "FRAUD"))
    r5 = (await post(client, transfer(s, 7, 122, 10)))[1]
    r6 = (await post(client, transfer(s, 8, 123, 10)))[1]
    assert (r5["decision"], r6["decision"]) == ("HOLD", "APPROVE")


async def test_zero_capacity_and_default_hold(client):
    s = await night(client, capacity=0, default=("HOLD", "NONE"))
    _, r = await post(client, transfer(s, 2, 1, 10))
    assert (r["decision"], r["reason_codes"], r["matched_rules"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], [])


async def test_features_see_declined_events_and_history_before_rules_update(client):
    s = await night(client, [rule("R-D", cond_rule({"fact": "event.amount", "op": "gte", "value": 500}, "DECLINE"))], balance=1000)
    await post(client, ev(s, 2, "LOGIN", 1, customer=CUSTOMER, device_id="D", geo="G", success=False))
    await post(client, transfer(s, 3, 2, 600))                       # declined by rule
    await post(client, transfer(s, 4, 3, 5000))                      # insufficient funds
    new = rule("R-N", cond_rule({"all": [{"fact": "f.out_count_10m", "op": "gte", "value": 2},
                                          {"fact": "f.failed_logins_20m", "op": "gte", "value": 1},
                                          {"fact": "account.balance", "op": "eq", "value": 1000}]}, "HOLD"))
    upd = ev(s, 5, "RULES_UPDATE", 4, rules={"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [new]})
    await post(client, upd)
    _, r = await post(client, transfer(s, 6, 5, 10))
    assert r["decision"] == "HOLD"
    assert r["facts"] == {"f.out_count_10m": 2, "f.failed_logins_20m": 1, "account.balance": 1000}


async def test_disabled_rules_skipped_and_not_echoed(client):
    off = rule("R-OFF", cond_rule({"fact": "f.out_sum_60m", "op": "gte", "value": 0}, "DECLINE"), enabled=False)
    on = rule("R-ON", cond_rule({"all": [{"fact": "txn.hour", "op": "gte", "value": 0},
                                          {"fact": "event.amount", "op": "gt", "value": 0},
                                          {"fact": "undefined:risk_score", "op": "is_missing", "value": None}]}, "APPROVE", "NONE"))
    s = await night(client, [off, on])
    _, r = await post(client, transfer(s, 2, 1, 10))
    assert r["matched_rules"] == ["R-ON"] and r["facts"] == {"txn.hour": 22}


async def test_explanation_present_on_money_events(client):
    s = await night(client)
    for e in (transfer(s, 2, 1, 10), credit(s, 3, 2, 10), transfer(s, 4, 3, 10**9)):
        _, r = await post(client, e)
        assert isinstance(r["explanation"], str) and r["explanation"]
    _, r = await post(client, ev(s, 5, "SESSION_END", 4))
    assert r == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
