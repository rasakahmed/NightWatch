"""All 400 validation. Pure: never touches session state, only reads it."""
from __future__ import annotations

import json
from typing import Any, Callable

from app import errors as E
from app.errors import bad
from app.timeutil import parse_date, parse_ts

EVENT_TYPES = frozenset({
    "SESSION_START", "SESSION_END", "RULES_UPDATE", "LOGIN", "DEVICE_CHANGE", "SIM_SWAP",
    "PASSWORD_RESET", "BENEFICIARY_ADD", "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
    "SALARY_CREDIT", "REMITTANCE_IN", "ANALYST_VERDICT",
})
MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})

# A field check returns True when the (present, non-null) value is valid.
Check = Callable[[Any], bool]


def is_int(v: Any) -> bool:
    return type(v) is int


def is_str(v: Any) -> bool:
    return type(v) is str


def is_bool(v: Any) -> bool:
    return type(v) is bool


def int_min(lo: int) -> Check:
    return lambda v: is_int(v) and v >= lo


def enum(values: frozenset) -> Check:
    return lambda v: is_str(v) and v in values


def is_ts(v: Any) -> bool:
    return parse_ts(v) is not None


# Special markers for the walker.
class Obj:
    def __init__(self, spec: dict) -> None:
        self.spec = spec


class ArrayOf:
    def __init__(self, item: Obj) -> None:
        self.item = item


NULLABLE_DATE = "nullable_date"   # key required, value null or a valid date
OPTIONAL_STR = "optional_str"     # key optional, value absent/null/str
ANY_OBJECT = "any_object"         # object, contents not validated

CUSTOMER = Obj({
    "id": is_str,
    "segment": enum(SEGMENTS),
    "age_band": enum(AGE_BANDS),
    "account_age_days": int_min(0),
    "last_active_days": int_min(0),
    "avg_monthly_out": int_min(0),
    "home_geo": is_str,
})
PARTY = {"account_id": is_str, "bank": is_str, "name": is_str}

TYPE_SPECS: dict[str, dict] = {
    "SESSION_START": {
        "config": Obj({
            "night_start": is_ts,
            "night_end": is_ts,
            "hold_capacity_per_hour": int_min(0),
            "gap_timeout_ms": int_min(1),
            "accounts": ArrayOf(Obj({"account_id": is_str, "customer_id": is_str, "balance": int_min(0)})),
            "rules": ANY_OBJECT,
        }),
    },
    "SESSION_END": {},
    "RULES_UPDATE": {"rules": ANY_OBJECT},
    "LOGIN": {"customer": CUSTOMER, "device_id": is_str, "geo": is_str, "success": is_bool},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": is_str, "new_device_id": is_str},
    "SIM_SWAP": {"customer": CUSTOMER},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": is_str, "method": is_str},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": Obj(dict(PARTY))},
    "TRANSFER": {
        "customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "rail": enum(RAILS),
        "device_id": is_str, "geo": is_str,
        "counterparty": Obj({**PARTY, "first_seen": NULLABLE_DATE}),
        "memo": OPTIONAL_STR,
    },
    "MFS_CASHOUT": {
        "customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "agent_id": is_str,
        "geo": is_str, "memo": OPTIONAL_STR,
    },
    "CARD_TXN": {
        "customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "card_id": is_str,
        "merchant": Obj({"id": is_str, "category": is_str, "country": is_str}),
        "entry_mode": enum(ENTRY_MODES),
    },
    "BILL_PAY": {"customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "biller_category": is_str},
    "SALARY_CREDIT": {"customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "source": is_str},
    "REMITTANCE_IN": {"customer": CUSTOMER, "account_id": is_str, "amount": int_min(1), "source_country": is_str},
    "ANALYST_VERDICT": {"ref_seq": int_min(1), "verdict": enum(VERDICTS)},
}

ENVELOPE: dict[str, Check] = {
    "session_id": is_str,
    "seq": int_min(1),
    "type": is_str,
    "ts": is_ts,
    "received_at": is_ts,
}


class _Found:
    def __init__(self) -> None:
        self.missing = False
        self.invalid = False


def _walk(obj: dict, spec: dict, found: _Found) -> None:
    for key, check in spec.items():
        present = key in obj
        value = obj.get(key)
        if check == OPTIONAL_STR:
            if present and value is not None and not is_str(value):
                found.invalid = True
            continue
        if check == NULLABLE_DATE:
            if not present:
                found.missing = True
            elif value is not None and parse_date(value) is None:
                found.invalid = True
            continue
        if not present or value is None:
            found.missing = True
            continue
        if check == ANY_OBJECT:
            if not isinstance(value, dict):
                found.invalid = True
        elif isinstance(check, Obj):
            if not isinstance(value, dict):
                found.invalid = True
            else:
                _walk(value, check.spec, found)
        elif isinstance(check, ArrayOf):
            if not isinstance(value, list):
                found.invalid = True
            else:
                for item in value:
                    if not isinstance(item, dict):
                        found.invalid = True
                    else:
                        _walk(item, check.item.spec, found)
        elif not check(value):
            found.invalid = True


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def parse_body(body: bytes) -> dict:
    try:
        text = body.decode("utf-8")
        obj = json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise bad(E.MALFORMED_JSON)
    if not isinstance(obj, dict):
        raise bad(E.MALFORMED_JSON)
    return obj


def validate(body: bytes, get_session: Callable[[str], Any]) -> dict:
    """Parse and validate one request body. Raises ApiError(400, ...). Returns the event dict.

    `get_session(session_id)` returns the session (with `.accounts`) or None.
    """
    ev = parse_body(body)

    for key in ENVELOPE:
        if ev.get(key) is None:
            raise bad(E.MISSING_FIELD)
    for key, check in ENVELOPE.items():
        if not check(ev[key]):
            raise bad(E.INVALID_FIELD)

    etype = ev["type"]
    if etype not in EVENT_TYPES:
        raise bad(E.UNKNOWN_TYPE)

    session = get_session(ev["session_id"])
    if etype != "SESSION_START" and session is None:
        raise bad(E.UNKNOWN_SESSION)

    found = _Found()
    _walk(ev, TYPE_SPECS[etype], found)
    if found.missing:
        raise bad(E.MISSING_FIELD)
    if found.invalid:
        raise bad(E.INVALID_FIELD)

    if etype in MONEY and session is not None:
        if ev["account_id"] not in session.accounts:
            raise bad(E.UNKNOWN_ACCOUNT)
        if etype == "TRANSFER" and ev["rail"] == "INTERNAL" and ev["counterparty"]["account_id"] not in session.accounts:
            raise bad(E.UNKNOWN_ACCOUNT)
    return ev
