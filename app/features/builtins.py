"""Built-in facts: account.balance, txn.*, counterparty.* and fact lookup for a money-out event."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from app.features.engine import compute_feature, get_path
from app.rules.evaluator import MISSING
from app.rules.keywords import BUILTIN_SET, EVENT_FIELD_SET, FEATURE_SET
from app.timeutil import dhaka, parse_date, whole_minutes


def builtin(name: str, ev: dict, etype: str, ts: datetime, session) -> Any:
    """Value of a built-in fact for a money-out event, or None when missing."""
    if name == "account.balance":
        return session.available.get(ev.get("account_id"))
    if name == "txn.hour":
        return dhaka(ts).hour
    if name == "txn.geo_is_home":
        geo = ev.get("geo")
        home = get_path(ev, ("customer", "home_geo"))
        if geo is None or home is None:
            return None
        return geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        amount = ev.get("amount")
        avg = get_path(ev, ("customer", "avg_monthly_out"))
        if type(amount) is not int or type(avg) is not int:
            return None
        return amount * 100 // max(1, avg)

    if etype != "TRANSFER":
        return None
    cp = ev.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        d = parse_date(cp.get("first_seen"))
        if d is None:
            return None
        return (dhaka(ts).date() - d).days
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in session.confirmed_fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cust = get_path(ev, ("customer", "id"))
        payee = cp.get("account_id")
        if cust is None or payee is None:
            return None
        for h in reversed(session.history):
            if (h.type == "BENEFICIARY_ADD" and get_path(h.event, ("customer", "id")) == cust
                    and get_path(h.event, ("beneficiary", "account_id")) == payee):
                return whole_minutes(ts, h.ts)
        return None
    return None


def make_lookup(ev: dict, etype: str, ts: datetime, session) -> Callable[[str], Any]:
    """Memoised fact lookup for one event; unknown names are missing."""
    cache: dict[str, Any] = {}

    def lookup(name: str) -> Any:
        if name in cache:
            return cache[name]
        if name in EVENT_FIELD_SET:
            val = get_path(ev, tuple(name.split(".")[1:]))
        elif name in BUILTIN_SET:
            val = builtin(name, ev, etype, ts, session)
        elif name in FEATURE_SET:
            val = compute_feature(name, ev, etype, ts, session.history)
        else:
            val = None
        if val is None:
            val = MISSING
        cache[name] = val
        return val

    return lookup
