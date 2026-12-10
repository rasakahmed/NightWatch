"""Money pipeline (Problem Statement 10.2): balances, holds, capacity, freeze, verdicts."""
from __future__ import annotations

from datetime import datetime

from app import responses as R
from app.features.builtins import make_lookup
from app.rules.evaluator import MISSING, evaluate
from app.session import Hold, SessionState
from app.timeutil import dhaka_bucket
from app.validator import MONEY_IN


def process_money(s: SessionState, ev: dict, etype: str, ts: datetime) -> dict:
    acct = ev["account_id"]
    amount = ev["amount"]

    # 1. money in
    if etype in MONEY_IN:
        s.available[acct] += amount
        bal = s.available[acct]
        return R.money("APPROVE", ["NONE"], [], [], bal, R.explain_money_in(etype, amount, bal))

    # 2. frozen
    if acct in s.frozen:
        return R.money("DECLINE", ["ACCOUNT_FROZEN"], [], [], s.available[acct], R.explain_frozen(acct))

    # 3. funds
    if s.available[acct] < amount:
        return R.money("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], s.available[acct],
                       R.explain_funds(s.available[acct], amount))

    # 4. rule engine
    ruleset = s.ruleset
    lookup = make_lookup(ev, etype, ts, s)
    result = evaluate(ruleset, lookup)
    facts = {}
    for name in ruleset.fact_names:
        v = lookup(name)
        facts[name] = None if v is MISSING else v
    decision = result.decision
    reason_codes = result.reason_codes
    matched_ids = [r.id for r in result.matched]

    # 5. hold capacity
    capacity_exceeded = False
    if decision == "HOLD":
        bucket = dhaka_bucket(ts)
        used = s.holds_used.get(bucket, 0)
        if used >= s.hold_capacity:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            capacity_exceeded = True
        else:
            s.holds_used[bucket] = used + 1

    # 6. freeze
    actions: list[dict] = []
    froze = None
    if decision == "DECLINE" and any(r.decision == "DECLINE" and r.freeze for r in result.matched):
        actions = [{"type": "FREEZE", "account_id": acct}]
        s.frozen.add(acct)
        froze = acct

    # 7. apply
    internal_receiver = None
    if etype == "TRANSFER" and ev.get("rail") == "INTERNAL":
        internal_receiver = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        s.available[acct] -= amount
        if internal_receiver is not None:
            s.available[internal_receiver] = s.available.get(internal_receiver, 0) + amount
    elif decision == "HOLD":
        s.available[acct] -= amount
        s.holds[ev["seq"]] = Hold(ev["seq"], acct, amount, internal_receiver)

    explanation = R.explain_rules(decision, reason_codes, result.matched, not result.matched,
                                  capacity_exceeded, froze, facts)
    return R.money(decision, reason_codes, matched_ids, actions, s.available[acct], explanation, facts)


def apply_verdict(s: SessionState, ev: dict) -> None:
    ref = ev["ref_seq"]
    verdict = ev["verdict"]
    hold = s.holds.get(ref)
    if hold is not None and hold.status == "OPEN":
        if verdict == "FRAUD":
            s.available[hold.account_id] += hold.amount
            hold.status = "RELEASED"
        else:
            hold.status = "CAPTURED"
            if hold.internal_receiver is not None:
                s.available[hold.internal_receiver] = s.available.get(hold.internal_receiver, 0) + hold.amount
    if verdict == "FRAUD":
        ref_ev = s.events_by_seq.get(ref)
        if ref_ev is not None and ref_ev.get("type") == "TRANSFER":
            payee = (ref_ev.get("counterparty") or {}).get("account_id")
            if payee is not None:
                s.confirmed_fraud_payees.add(payee)
