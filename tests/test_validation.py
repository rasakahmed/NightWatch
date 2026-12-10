import copy
import json

import pytest

from tests.conftest import CUSTOMER, ev, post, sid, start_event, transfer


async def started(client):
    s = sid()
    st, body = await post(client, start_event(s))
    assert st == 200, body
    return s


def money_events(s):
    c = CUSTOMER
    return {
        "TRANSFER": transfer(s, 2, 1, 100),
        "MFS_CASHOUT": ev(s, 2, "MFS_CASHOUT", 1, customer=c, account_id="A-1", amount=100, agent_id="AG", geo="Dhaka"),
        "CARD_TXN": ev(s, 2, "CARD_TXN", 1, customer=c, account_id="A-1", amount=100, card_id="K",
                       merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS"),
        "BILL_PAY": ev(s, 2, "BILL_PAY", 1, customer=c, account_id="A-1", amount=100, biller_category="GAS"),
        "SALARY_CREDIT": ev(s, 2, "SALARY_CREDIT", 1, customer=c, account_id="A-1", amount=100, source="ACME"),
        "REMITTANCE_IN": ev(s, 2, "REMITTANCE_IN", 1, customer=c, account_id="A-1", amount=100, source_country="AE"),
    }


def other_events(s):
    c = CUSTOMER
    return {
        "LOGIN": ev(s, 2, "LOGIN", 1, customer=c, device_id="D", geo="Dhaka", success=True),
        "DEVICE_CHANGE": ev(s, 2, "DEVICE_CHANGE", 1, customer=c, old_device_id="D1", new_device_id="D2"),
        "SIM_SWAP": ev(s, 2, "SIM_SWAP", 1, customer=c),
        "PASSWORD_RESET": ev(s, 2, "PASSWORD_RESET", 1, customer=c, device_id="D", method="SMS_OTP"),
        "BENEFICIARY_ADD": ev(s, 2, "BENEFICIARY_ADD", 1, customer=c,
                              beneficiary={"account_id": "X-9", "bank": "B", "name": "N"}),
        "ANALYST_VERDICT": ev(s, 2, "ANALYST_VERDICT", 1, ref_seq=1, verdict="LEGIT"),
        "RULES_UPDATE": ev(s, 2, "RULES_UPDATE", 1, rules={"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}),
        "SESSION_END": ev(s, 2, "SESSION_END", 1),
    }


async def expect(client, event, code, status=400):
    st, body = await post(client, event)
    assert (st, body) == (status, {"error": code}), (event, st, body)


# ---------------------------------------------------------------- malformed JSON
@pytest.mark.parametrize("raw", [b"{", b"[]", b"42", b'"x"', b"null", b"", b"\xff\xfe{}", b'{"a": NaN}',
                                 b'{"a": Infinity}', b"{'a':1}"])
async def test_malformed(client, raw):
    await expect(client, raw, "MALFORMED_JSON")


# ---------------------------------------------------------------- envelope
@pytest.mark.parametrize("field", ["session_id", "seq", "type", "ts", "received_at"])
async def test_envelope_missing_and_null(client, field):
    s = await started(client)
    e = ev(s, 2, "SIM_SWAP", 1, customer=CUSTOMER)
    e2 = copy.deepcopy(e)
    del e[field]
    await expect(client, e, "MISSING_FIELD")
    e2[field] = None
    await expect(client, e2, "MISSING_FIELD")


@pytest.mark.parametrize("field,value", [
    ("session_id", 5), ("seq", "2"), ("seq", 2.0), ("seq", True), ("seq", 0), ("seq", -1), ("type", 7),
    ("ts", "2026-12-10T22:01:00Z"), ("ts", "2026-12-10 22:01:00+06:00"), ("ts", "2026-13-10T22:01:00+06:00"),
    ("ts", "2026-12-10T25:01:00+06:00"), ("ts", "2026-02-30T22:01:00+06:00"), ("ts", "2026-12-10T22:01:00.5+06:00"),
    ("received_at", "yesterday"), ("ts", 1234),
])
async def test_envelope_invalid(client, field, value):
    s = await started(client)
    e = ev(s, 2, "SIM_SWAP", 1, customer=CUSTOMER)
    e[field] = value
    await expect(client, e, "INVALID_FIELD")


async def test_unknown_type(client):
    s = await started(client)
    await expect(client, ev(s, 2, "WITHDRAWAL", 1, customer=CUSTOMER), "UNKNOWN_TYPE")
    await expect(client, ev(s, 2, "transfer", 1, customer=CUSTOMER), "UNKNOWN_TYPE")


async def test_unknown_session(client):
    await expect(client, ev("S-nope", 2, "SIM_SWAP", 1, customer=CUSTOMER), "UNKNOWN_SESSION")
    await expect(client, ev("S-nope", 2, "SESSION_END", 1), "UNKNOWN_SESSION")


# ---------------------------------------------------------------- per-type required fields
async def test_all_valid_events_accepted(client):
    s = await started(client)
    seq = 2
    events = list(money_events(s).values()) + [v for k, v in other_events(s).items() if k != "SESSION_END"]
    for e in events:
        e["seq"] = seq
        seq += 1
        st, body = await post(client, e)
        assert st == 200, (e["type"], body)


def _paths(obj, prefix=()):
    for k, v in obj.items():
        yield prefix + (k,)
        if isinstance(v, dict) and k not in ("rules",):
            yield from _paths(v, prefix + (k,))


ENVELOPE = {"session_id", "seq", "type", "ts", "received_at"}


@pytest.mark.parametrize("etype", ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN",
                                   "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
                                   "ANALYST_VERDICT", "RULES_UPDATE"])
async def test_every_required_field_missing_or_null(client, etype):
    s = await started(client)
    base = {**money_events(s), **other_events(s)}[etype]
    for path in _paths(base):
        if path[0] in ENVELOPE or path[-1] == "memo":
            continue
        for mode in ("absent", "null"):
            e = copy.deepcopy(base)
            parent = e
            for p in path[:-1]:
                parent = parent[p]
            if mode == "absent":
                del parent[path[-1]]
            else:
                parent[path[-1]] = None
            if path == ("counterparty", "first_seen") and mode == "null":
                continue  # null first_seen is valid
            await expect(client, e, "MISSING_FIELD")


@pytest.mark.parametrize("etype,path,value", [
    ("TRANSFER", ("amount",), 0), ("TRANSFER", ("amount",), -5), ("TRANSFER", ("amount",), 15000.0),
    ("TRANSFER", ("amount",), "100"), ("TRANSFER", ("amount",), True), ("TRANSFER", ("rail",), "SWIFT"),
    ("TRANSFER", ("rail",), "npsb"), ("TRANSFER", ("counterparty",), "X-1"),
    ("TRANSFER", ("counterparty", "first_seen"), "2026-13-01"), ("TRANSFER", ("counterparty", "first_seen"), 20261201),
    ("TRANSFER", ("counterparty", "first_seen"), "2026-12-01T00:00:00+06:00"), ("TRANSFER", ("memo",), 5),
    ("TRANSFER", ("customer", "segment"), "VIP"), ("TRANSFER", ("customer", "age_band"), "60-70"),
    ("TRANSFER", ("customer", "account_age_days"), -1), ("TRANSFER", ("customer", "avg_monthly_out"), 1.5),
    ("TRANSFER", ("customer",), []), ("TRANSFER", ("customer", "id"), 113), ("TRANSFER", ("geo",), False),
    ("MFS_CASHOUT", ("agent_id",), 1), ("MFS_CASHOUT", ("memo",), ["x"]),
    ("CARD_TXN", ("entry_mode",), "CHIP"), ("CARD_TXN", ("merchant", "country"), None),
    ("BILL_PAY", ("biller_category",), 3), ("SALARY_CREDIT", ("amount",), 1e3),
    ("LOGIN", ("success",), "false"), ("LOGIN", ("success",), 0),
    ("ANALYST_VERDICT", ("ref_seq",), 0), ("ANALYST_VERDICT", ("ref_seq",), "3"), ("ANALYST_VERDICT", ("verdict",), "fraud"),
    ("RULES_UPDATE", ("rules",), "rules"), ("BENEFICIARY_ADD", ("beneficiary", "bank"), 1),
])
async def test_invalid_fields(client, etype, path, value):
    s = await started(client)
    e = copy.deepcopy({**money_events(s), **other_events(s)}[etype])
    parent = e
    for p in path[:-1]:
        parent = parent[p]
    parent[path[-1]] = value
    code = "MISSING_FIELD" if value is None else "INVALID_FIELD"
    await expect(client, e, code)


async def test_memo_optional_and_extra_fields_ignored(client):
    s = await started(client)
    e = transfer(s, 2, 1, 100, memo=None, extra_field={"x": [1]})
    e["counterparty"]["extra"] = 1
    e["customer"] = {**CUSTOMER, "vip": True}
    st, _ = await post(client, e)
    assert st == 200
    e = transfer(s, 3, 2, 100)
    e.pop("memo", None)
    st, _ = await post(client, e)
    assert st == 200
    st, _ = await post(client, transfer(s, 4, 3, 100, first_seen="2026-01-01"))
    assert st == 200


async def test_unknown_account(client):
    s = await started(client)
    await expect(client, transfer(s, 2, 1, 100, account="A-999"), "UNKNOWN_ACCOUNT")
    await expect(client, transfer(s, 2, 1, 100, rail="INTERNAL", payee="A-999"), "UNKNOWN_ACCOUNT")
    await expect(client, ev(s, 2, "SALARY_CREDIT", 1, customer=CUSTOMER, account_id="A-7", amount=1, source="x"),
                 "UNKNOWN_ACCOUNT")
    st, _ = await post(client, transfer(s, 2, 1, 100, rail="INTERNAL", payee="A-2"))
    assert st == 200
    st, _ = await post(client, transfer(s, 3, 2, 100, payee="X-not-ours"))
    assert st == 200


async def test_session_start_config_validation(client):
    for mutate, code in [
        (lambda c: c.pop("gap_timeout_ms"), "MISSING_FIELD"),
        (lambda c: c.__setitem__("gap_timeout_ms", 0), "INVALID_FIELD"),
        (lambda c: c.__setitem__("hold_capacity_per_hour", -1), "INVALID_FIELD"),
        (lambda c: c.__setitem__("accounts", {}), "INVALID_FIELD"),
        (lambda c: c["accounts"][0].__setitem__("balance", -1), "INVALID_FIELD"),
        (lambda c: c["accounts"][0].pop("customer_id"), "MISSING_FIELD"),
        (lambda c: c.__setitem__("night_end", "tomorrow"), "INVALID_FIELD"),
        (lambda c: c.pop("rules"), "MISSING_FIELD"),
    ]:
        s = sid()
        e = start_event(s)
        mutate(e["config"])
        await expect(client, e, code)
        # nothing was created: the session is still unknown
        await expect(client, ev(s, 2, "SESSION_END", 1), "UNKNOWN_SESSION")
    s = sid()
    e = start_event(s)
    e["config"] = "x"
    await expect(client, e, "INVALID_FIELD")


async def test_400_does_not_take_the_seq(client):
    s = await started(client)
    bad = transfer(s, 2, 1, 100)
    bad["amount"] = -1
    await expect(client, bad, "INVALID_FIELD")
    st, body = await post(client, transfer(s, 2, 1, 100))
    assert st == 200 and body["decision"] == "APPROVE"
