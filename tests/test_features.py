from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.features.builtins import builtin
from app.features.engine import HistEvent, compute_feature
from app.features.registry import FEATURES, _amount_gte_10000, _amount_lte_100, _succeeded
from app.timeutil import DHAKA

T0 = datetime(2026, 12, 10, 23, 0, 0, tzinfo=DHAKA)
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def make(etype, at: datetime, acct="A-1", cust="C-1", card="K-1", device="D-1", payee="X-1", amount=500,
         success=False, agent="AG-1", memo="m", method="SMS_OTP", new_device="D-9", first_seen=None, **extra):
    e = {"type": etype, "ts": at.isoformat(), "customer": {**CUST, "id": cust}}
    if etype in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"):
        e["account_id"] = acct
        e["amount"] = amount
    if etype == "TRANSFER":
        e.update(rail="NPSB", device_id=device, geo="Dhaka", memo=memo,
                 counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen})
    elif etype == "MFS_CASHOUT":
        e.update(agent_id=agent, geo="Dhaka", memo=memo)
    elif etype == "CARD_TXN":
        e.update(card_id=card, merchant={"id": "M", "category": "G", "country": "BD"}, entry_mode="POS")
    elif etype == "BILL_PAY":
        e.update(biller_category="GAS")
    elif etype == "LOGIN":
        e.update(device_id=device, geo="Dhaka", success=success)
    elif etype == "PASSWORD_RESET":
        e.update(device_id=device, method=method)
    elif etype == "DEVICE_CHANGE":
        e.update(old_device_id="D-0", new_device_id=new_device)
    e.update(extra)
    return e


def hist(*events):
    return [HistEvent(i + 1, e["type"], datetime.fromisoformat(e["ts"]), e) for i, e in enumerate(events)]


def feat(name, current, history=()):
    return compute_feature(name, current, current["type"], datetime.fromisoformat(current["ts"]), list(history))


def _good_amount(f):
    if f.filter is _amount_gte_10000:
        return 20000
    if f.filter is _amount_lte_100:
        return 50
    return 500


def _past(f, at, **kw):
    kw.setdefault("amount", _good_amount(f))
    kw.setdefault("success", f.filter is _succeeded)
    return make(f.types[0], at, **kw)


def _current(f, **kw):
    return make("CARD_TXN" if f.key == "card" else "TRANSFER", T0, **kw)


WINDOWED = sorted(n for n, f in FEATURES.items() if f.window is not None)
LATEST = sorted(n for n, f in FEATURES.items() if f.window is None)
KEY_KW = {"account": "acct", "customer": "cust", "card": "card", "device": "device", "payee": "payee"}


def _delta(name, past_events):
    f = FEATURES[name]
    cur = _current(f, amount=1)
    base = feat(name, cur)
    with_h = feat(name, cur, hist(*past_events))
    if f.agg == "max":
        return with_h if with_h != base else None
    return with_h - base


def test_registry_is_complete():
    expected = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_max_120m",
        "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m",
        "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
        "f.failed_logins_60m", "f.last_memo", "f.last_out_memo", "f.last_reset_method",
        "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
        "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_count_10m",
        "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m", "f.out_new_sum_90m",
        "f.out_sum_30m_inc", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m",
        "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
    }
    assert set(FEATURES) == expected


@pytest.mark.parametrize("name", ["f.failed_logins_25m", "f.out_count_60m", "f.out_sum_45m", "f.risk", "f.card_max_60m"])
def test_undefined_features_are_missing(name):
    assert feat(name, make("TRANSFER", T0)) is None


@pytest.mark.parametrize("name", WINDOWED)
def test_window_boundaries_key_and_filter(name):
    f = FEATURES[name]
    w = timedelta(minutes=f.window)
    # different agents / senders / devices so distinct counts grow
    distinct_kw = {"agent": "AG-other", "acct": "A-other", "cust": "C-other", "device": "D-other"}
    def past(at, **kw):
        if f.agg == "distinct":
            field = f.field[-1] if f.field[0] != "customer" else "cust"
            m = {"agent_id": "agent", "account_id": "acct", "device_id": "device", "cust": "cust"}[field]
            if KEY_KW[f.key] != m:
                kw.setdefault(m, distinct_kw[m])
        if f.agg == "max":
            kw.setdefault("amount", 10**6 if f.filter is None else _good_amount(f))
        return _past(f, at, **kw)

    on_boundary = past(T0 - w)
    inside = past(T0 - timedelta(seconds=1))
    outside = past(T0 - w - timedelta(seconds=1))
    unit = {"count": 1, "distinct": 1, "sum": _good_amount(f), "max": 10**6}[f.agg]

    assert _delta(name, [on_boundary]) == unit
    assert _delta(name, [inside]) == unit
    assert _delta(name, [outside]) in (0, None)
    wrong_key = past(T0 - timedelta(minutes=1), **{KEY_KW[f.key]: "OTHER-KEY"})
    assert _delta(name, [wrong_key]) in (0, None)
    if f.agg in ("count", "sum"):
        many = [past(T0 - timedelta(minutes=1)), past(T0 - timedelta(minutes=2)), past(T0 - timedelta(minutes=3))]
        assert _delta(name, many) == 3 * unit
    if f.filter is not None:
        if f.filter in (_amount_gte_10000,):
            failing = past(T0 - timedelta(minutes=1), amount=9999)
        elif f.filter is _amount_lte_100:
            failing = past(T0 - timedelta(minutes=1), amount=101)
        elif name == "f.out_new_sum_90m":
            failing = past(T0 - timedelta(minutes=1), first_seen="2026-01-01")
        else:
            failing = past(T0 - timedelta(minutes=1), success=True)
        assert _delta(name, [failing]) in (0, None)
    # current event lacking the key -> missing
    cur = make("BILL_PAY" if f.key in ("card", "device", "payee") else "SIM_SWAP", T0)
    if f.key in ("account", "customer"):
        cur = {k: v for k, v in make("TRANSFER", T0).items() if k not in ("account_id", "customer")}
    assert feat(name, cur, hist(past(T0 - timedelta(minutes=1)))) is None


@pytest.mark.parametrize("name,cur_type,expected_alone", [
    ("f.agents_90m", "MFS_CASHOUT", 1), ("f.cp_senders_30m", "TRANSFER", 1), ("f.senders_15m", "TRANSFER", 1),
    ("f.senders_to_cp_60m", "TRANSFER", 1), ("f.card_max_120m", "CARD_TXN", 777), ("f.out_sum_30m_inc", "BILL_PAY", 777),
    ("f.payers_60m", "TRANSFER", 0), ("f.card_max_30m", "CARD_TXN", None), ("f.out_sum_30m", "TRANSFER", 0),
    ("f.out_count_10m", "TRANSFER", 0), ("f.cashouts_10m", "MFS_CASHOUT", 0), ("f.tr_max_60m", "TRANSFER", None),
    ("f.cash_max_45m", "MFS_CASHOUT", None), ("f.out_new_sum_90m", "TRANSFER", 0),
])
def test_current_event_inclusion(name, cur_type, expected_alone):
    assert feat(name, make(cur_type, T0, amount=777)) == expected_alone


def test_include_current_does_not_double_count_same_sender():
    past = make("TRANSFER", T0 - timedelta(minutes=5), acct="A-1", payee="X-1")
    assert feat("f.senders_15m", make("TRANSFER", T0, acct="A-1", payee="X-1"), hist(past)) == 1
    assert feat("f.senders_15m", make("TRANSFER", T0, acct="A-2", payee="X-1"), hist(past)) == 2
    assert feat("f.payers_60m", make("TRANSFER", T0, acct="A-2", payee="X-1"), hist(past)) == 1


def test_agents_current_not_qualifying_type():
    past = make("MFS_CASHOUT", T0 - timedelta(minutes=5), agent="AG-1")
    assert feat("f.agents_90m", make("TRANSFER", T0), hist(past)) == 1
    assert feat("f.agents_90m", make("MFS_CASHOUT", T0, agent="AG-2"), hist(past)) == 2
    assert feat("f.agents_90m", make("MFS_CASHOUT", T0, agent="AG-1"), hist(past)) == 1


def test_distinct_values_of_different_types_differ():
    a = make("MFS_CASHOUT", T0 - timedelta(minutes=5), agent="1")
    b = make("MFS_CASHOUT", T0 - timedelta(minutes=4), agent=1)
    c = make("MFS_CASHOUT", T0 - timedelta(minutes=3), agent=True)
    d = make("MFS_CASHOUT", T0 - timedelta(minutes=2), agent=None)
    assert feat("f.agents_90m", make("TRANSFER", T0), hist(a, b, c, d)) == 3


def test_cust_amt_skips_logins():
    h = hist(make("LOGIN", T0 - timedelta(minutes=10)), make("TRANSFER", T0 - timedelta(minutes=5), amount=300),
             make("MFS_CASHOUT", T0 - timedelta(minutes=4), amount=999))
    assert feat("f.cust_amt_60m", make("TRANSFER", T0, amount=5), h) == 300


def test_out_new_sum_filters_known_payees():
    h = hist(make("TRANSFER", T0 - timedelta(minutes=5), amount=100, first_seen=None),
             make("TRANSFER", T0 - timedelta(minutes=4), amount=200, first_seen="2026-01-01"))
    assert feat("f.out_new_sum_90m", make("TRANSFER", T0), h) == 100


def test_dev_people_counts_customers_on_device():
    h = hist(make("LOGIN", T0 - timedelta(minutes=5), cust="C-1"), make("LOGIN", T0 - timedelta(minutes=4), cust="C-2"),
             make("TRANSFER", T0 - timedelta(minutes=3), cust="C-3"), make("MFS_CASHOUT", T0 - timedelta(minutes=2), cust="C-4"))
    assert feat("f.dev_people_60m", make("TRANSFER", T0, cust="C-1"), h) == 3
    assert feat("f.dev_people_60m", make("MFS_CASHOUT", T0), h) is None   # cash-outs carry no device


def test_mins_since_floor_and_latest_only():
    h = hist(make("SIM_SWAP", T0 - timedelta(minutes=30)), make("SIM_SWAP", T0 - timedelta(minutes=15, seconds=59)))
    assert feat("f.mins_since_sim_swap", make("TRANSFER", T0), h) == 15
    assert feat("f.mins_since_sim_swap", make("TRANSFER", T0, cust="C-2"), h) is None
    assert feat("f.mins_since_sim_swap", make("TRANSFER", T0)) is None
    h2 = hist(make("SIM_SWAP", T0 - timedelta(seconds=59)))
    assert feat("f.mins_since_sim_swap", make("TRANSFER", T0), h2) == 0


def test_mins_since_login_vs_fail():
    h = hist(make("LOGIN", T0 - timedelta(minutes=20), success=True), make("LOGIN", T0 - timedelta(minutes=7), success=False))
    cur = make("TRANSFER", T0)
    assert feat("f.mins_since_login", cur, h) == 20
    assert feat("f.mins_since_fail", cur, h) == 7


def test_mins_since_out_any_out_type_same_account():
    h = hist(make("BILL_PAY", T0 - timedelta(minutes=9)), make("CARD_TXN", T0 - timedelta(minutes=3), acct="A-2"))
    assert feat("f.mins_since_out", make("TRANSFER", T0), h) == 9


def test_latest_memo_stops_at_latest_event():
    h = hist(make("TRANSFER", T0 - timedelta(minutes=50), memo="old"),
             make("MFS_CASHOUT", T0 - timedelta(minutes=40), memo="cash memo"),
             make("TRANSFER", T0 - timedelta(minutes=30), memo=None))
    cur = make("TRANSFER", T0)
    assert feat("f.last_memo", cur, h) is None
    assert feat("f.last_out_memo", cur, h) is None
    h2 = hist(make("TRANSFER", T0 - timedelta(minutes=50), memo="old"),
              make("MFS_CASHOUT", T0 - timedelta(minutes=40), memo="cash memo"))
    assert feat("f.last_memo", cur, h2) == "old"
    assert feat("f.last_out_memo", cur, h2) == "cash memo"
    h3 = hist({k: v for k, v in make("TRANSFER", T0 - timedelta(minutes=5)).items() if k != "memo"})
    assert feat("f.last_memo", cur, h3) is None
    assert feat("f.last_memo", cur, hist(make("TRANSFER", T0 - timedelta(minutes=5), memo=""))) == ""


def test_last_reset_method_and_new_device_and_device_change():
    h = hist(make("PASSWORD_RESET", T0 - timedelta(minutes=12), method="CALL_CENTER"),
             make("DEVICE_CHANGE", T0 - timedelta(minutes=8), new_device="D-new"))
    cur = make("TRANSFER", T0)
    assert feat("f.last_reset_method", cur, h) == "CALL_CENTER"
    assert feat("f.mins_since_reset", cur, h) == 12
    assert feat("f.new_device", cur, h) == "D-new"
    assert feat("f.mins_since_device_change", cur, h) == 8


def test_card_features():
    h = hist(make("CARD_TXN", T0 - timedelta(minutes=9), amount=50), make("CARD_TXN", T0 - timedelta(minutes=4), amount=100),
             make("CARD_TXN", T0 - timedelta(minutes=2), amount=5000), make("CARD_TXN", T0 - timedelta(minutes=1), card="K-2"))
    cur = make("CARD_TXN", T0, amount=20)
    assert feat("f.card_cnt_5m", cur, h) == 2
    assert feat("f.card_count_10m", cur, h) == 3
    assert feat("f.small_card_10m", cur, h) == 2
    assert feat("f.card_max_30m", cur, h) == 5000
    assert feat("f.card_max_120m", make("CARD_TXN", T0, amount=9000), h) == 9000
    assert feat("f.card_30m", make("TRANSFER", T0), h) is None


def test_cash_count_by_customer_vs_cashouts_by_account():
    h = hist(make("MFS_CASHOUT", T0 - timedelta(minutes=5), acct="A-9", cust="C-1"))
    cur = make("MFS_CASHOUT", T0, acct="A-1", cust="C-1")
    assert feat("f.cash_count_60m", cur, h) == 1
    assert feat("f.cashouts_10m", cur, h) == 0


# ------------------------------------------------------------------ built-ins
def session(**kw):
    return SimpleNamespace(available={"A-1": 80000}, confirmed_fraud_payees=set(), history=[], **kw)


def test_builtins_transfer():
    s = session()
    e = make("TRANSFER", T0, amount=15000, first_seen="2026-12-01")
    assert builtin("account.balance", e, "TRANSFER", T0, s) == 80000
    assert builtin("txn.hour", e, "TRANSFER", T0, s) == 23
    assert builtin("txn.geo_is_home", e, "TRANSFER", T0, s) is False
    assert builtin("txn.amount_pct_of_monthly_avg", e, "TRANSFER", T0, s) == 50
    assert builtin("counterparty.is_new", e, "TRANSFER", T0, s) is False
    assert builtin("counterparty.first_seen_days", e, "TRANSFER", T0, s) == 9
    assert builtin("counterparty.confirmed_fraud", e, "TRANSFER", T0, s) is False
    s.confirmed_fraud_payees.add("X-1")
    assert builtin("counterparty.confirmed_fraud", e, "TRANSFER", T0, s) is True
    assert builtin("counterparty.mins_since_beneficiary_add", e, "TRANSFER", T0, s) is None
    e2 = make("TRANSFER", T0, first_seen=None)
    assert builtin("counterparty.is_new", e2, "TRANSFER", T0, s) is True
    assert builtin("counterparty.first_seen_days", e2, "TRANSFER", T0, s) is None


def test_builtins_utc_hour_and_dates():
    t = datetime(2026, 12, 11, 0, 30, tzinfo=DHAKA)
    e = make("TRANSFER", t, first_seen="2026-12-10")
    assert builtin("txn.hour", e, "TRANSFER", t, session()) == 0
    assert builtin("counterparty.first_seen_days", e, "TRANSFER", t, session()) == 1


def test_builtins_on_other_types():
    s = session()
    card = make("CARD_TXN", T0, amount=1)
    for name in ("txn.geo_is_home", "counterparty.is_new", "counterparty.first_seen_days",
                 "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"):
        assert builtin(name, card, "CARD_TXN", T0, s) is None
    cash = make("MFS_CASHOUT", T0)
    cash["geo"] = "Rajshahi"
    assert builtin("txn.geo_is_home", cash, "MFS_CASHOUT", T0, s) is True
    zero = make("BILL_PAY", T0, amount=7)
    zero["customer"]["avg_monthly_out"] = 0
    assert builtin("txn.amount_pct_of_monthly_avg", zero, "BILL_PAY", T0, s) == 700


def test_mins_since_beneficiary_add():
    ba = {"type": "BENEFICIARY_ADD", "ts": (T0 - timedelta(minutes=42, seconds=30)).isoformat(),
          "customer": {**CUST}, "beneficiary": {"account_id": "X-1", "bank": "B", "name": "N"}}
    other_payee = dict(ba, beneficiary={"account_id": "X-2", "bank": "B", "name": "N"},
                       ts=(T0 - timedelta(minutes=5)).isoformat())
    other_cust = dict(ba, customer={**CUST, "id": "C-9"}, ts=(T0 - timedelta(minutes=3)).isoformat())
    s = session()
    s.history = hist(ba, other_payee, other_cust)
    e = make("TRANSFER", T0, payee="X-1")
    assert builtin("counterparty.mins_since_beneficiary_add", e, "TRANSFER", T0, s) == 42
