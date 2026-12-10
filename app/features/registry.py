"""Declarative spec of every feature in the keyword table (Rule Language section 2).

No other feature exists: any other f.* name is undefined and always missing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

KEYS: dict[str, tuple[str, ...]] = {
    "account": ("account_id",),
    "customer": ("customer", "id"),
    "card": ("card_id",),
    "device": ("device_id",),
    "payee": ("counterparty", "account_id"),
}


def _failed(ev: dict) -> bool:
    return ev.get("success") is False


def _succeeded(ev: dict) -> bool:
    return ev.get("success") is True


def _amount(ev: dict) -> Any:
    a = ev.get("amount")
    return a if type(a) is int else None


def _amount_gte_10000(ev: dict) -> bool:
    a = _amount(ev)
    return a is not None and a >= 10000


def _amount_lte_100(ev: dict) -> bool:
    a = _amount(ev)
    return a is not None and a <= 100


def _first_seen_missing(ev: dict) -> bool:
    cp = ev.get("counterparty")
    return not isinstance(cp, dict) or cp.get("first_seen") is None


@dataclass(frozen=True)
class Feature:
    name: str
    agg: str                      # count | distinct | sum | max | latest | mins_since
    types: tuple[str, ...]
    key: str
    window: int | None = None     # minutes; None = no window (latest earlier event)
    include_current: bool = False
    field: tuple[str, ...] | None = None   # aggregated field path (distinct/latest/sum/max)
    filter: Callable[[dict], bool] | None = None


def _f(name: str, agg: str, types: tuple[str, ...], key: str, **kw: Any) -> Feature:
    return Feature(name=name, agg=agg, types=types, key=key, **kw)


AMOUNT = ("amount",)

_SPECS: list[Feature] = [
    _f("f.agents_90m", "distinct", ("MFS_CASHOUT",), "account", window=90, include_current=True, field=("agent_id",)),
    _f("f.bills_20m", "count", ("BILL_PAY",), "account", window=20),
    _f("f.card_30m", "count", ("CARD_TXN",), "card", window=30),
    _f("f.card_cnt_5m", "count", ("CARD_TXN",), "card", window=5),
    _f("f.card_count_10m", "count", ("CARD_TXN",), "card", window=10),
    _f("f.card_max_120m", "max", ("CARD_TXN",), "card", window=120, include_current=True, field=AMOUNT),
    _f("f.card_max_30m", "max", ("CARD_TXN",), "card", window=30, field=AMOUNT),
    _f("f.card_txn_15m", "count", ("CARD_TXN",), "card", window=15),
    _f("f.cash_count_60m", "count", ("MFS_CASHOUT",), "customer", window=60),
    _f("f.cash_max_45m", "max", ("MFS_CASHOUT",), "account", window=45, field=AMOUNT),
    _f("f.cashouts_10m", "count", ("MFS_CASHOUT",), "account", window=10),
    _f("f.cp_senders_30m", "distinct", ("TRANSFER",), "payee", window=30, include_current=True, field=("account_id",)),
    _f("f.cust_amt_60m", "sum", ("TRANSFER", "LOGIN"), "customer", window=60, field=AMOUNT),
    _f("f.dev_big_60m", "count", ("TRANSFER", "MFS_CASHOUT"), "device", window=60, filter=_amount_gte_10000),
    _f("f.dev_fail_30m", "count", ("LOGIN",), "device", window=30, filter=_failed),
    _f("f.dev_people_60m", "distinct", ("LOGIN", "TRANSFER"), "device", window=60, field=("customer", "id")),
    _f("f.devices_60m", "distinct", ("LOGIN",), "customer", window=60, field=("device_id",)),
    _f("f.failed_25m", "count", ("LOGIN",), "customer", window=25, filter=_failed),
    *[_f(f"f.failed_logins_{n}m", "count", ("LOGIN",), "customer", window=n, filter=_failed) for n in (20, 30, 45, 60)],
    _f("f.last_memo", "latest", ("TRANSFER",), "account", field=("memo",)),
    _f("f.last_out_memo", "latest", ("TRANSFER", "MFS_CASHOUT"), "account", field=("memo",)),
    _f("f.last_reset_method", "latest", ("PASSWORD_RESET",), "customer", field=("method",)),
    _f("f.mins_since_device_change", "mins_since", ("DEVICE_CHANGE",), "customer"),
    _f("f.mins_since_fail", "mins_since", ("LOGIN",), "customer", filter=_failed),
    _f("f.mins_since_login", "mins_since", ("LOGIN",), "customer", filter=_succeeded),
    _f("f.mins_since_out", "mins_since", OUT, "account"),
    _f("f.mins_since_reset", "mins_since", ("PASSWORD_RESET",), "customer"),
    _f("f.mins_since_sim_swap", "mins_since", ("SIM_SWAP",), "customer"),
    _f("f.new_device", "latest", ("DEVICE_CHANGE",), "customer", field=("new_device_id",)),
    _f("f.out_cnt_60m", "count", OUT, "account", window=60),
    *[_f(f"f.out_count_{n}m", "count", OUT, "account", window=n) for n in (10, 15, 20, 25, 30)],
    _f("f.out_new_sum_90m", "sum", ("TRANSFER",), "account", window=90, field=AMOUNT, filter=_first_seen_missing),
    _f("f.out_sum_30m_inc", "sum", OUT, "account", window=30, include_current=True, field=AMOUNT),
    *[_f(f"f.out_sum_{n}m", "sum", OUT, "account", window=n, field=AMOUNT) for n in (15, 30, 60, 90)],
    _f("f.payers_60m", "distinct", ("TRANSFER",), "payee", window=60, field=("account_id",)),
    _f("f.senders_15m", "distinct", ("TRANSFER",), "payee", window=15, include_current=True, field=("account_id",)),
    _f("f.senders_to_cp_60m", "distinct", ("TRANSFER",), "payee", window=60, include_current=True, field=("account_id",)),
    _f("f.small_card_10m", "count", ("CARD_TXN",), "card", window=10, filter=_amount_lte_100),
    _f("f.tr_max_60m", "max", ("TRANSFER",), "account", window=60, field=AMOUNT),
]

FEATURES: dict[str, Feature] = {f.name: f for f in _SPECS}
assert len(FEATURES) == len(_SPECS), "duplicate feature name"
