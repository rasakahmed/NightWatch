from __future__ import annotations

import copy
import itertools
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import sequencer  # noqa: E402
from app.main import app  # noqa: E402
from app.rules import compiler  # noqa: E402

NIGHT0_CANDIDATES = [ROOT / "docs" / "Night_Watch_Night_0.json", ROOT / "problem_set" / "Night_Watch_Night_0.json"]

# Expected compiled rules of Night 0 (Rule Language 1.7).
R_ATO_02_WHEN = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]},
]}
R_ATO_02 = {"when": R_ATO_02_WHEN, "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}
R_ATO_03 = {"when": {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}


def night0() -> dict | None:
    for p in NIGHT0_CANDIDATES:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


def seed_night0(night: dict) -> None:
    by_id = {"R-ATO-02": R_ATO_02, "R-ATO-03": R_ATO_03}
    for d in night["deliveries"]:
        ev = d["event"]
        rules = (ev.get("config") or {}).get("rules") if ev.get("type") == "SESSION_START" else ev.get("rules")
        if isinstance(rules, dict):
            for r in rules["rules"]:
                compiler.seed(r["text"], by_id[r["id"]])


@pytest.fixture(autouse=True)
async def _clean():
    sequencer.reset()
    yield
    sequencer.reset()


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=15) as c:
        yield c


_ids = itertools.count(1)


def sid() -> str:
    return f"S-T{next(_ids)}-{os.getpid()}"


CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CUSTOMER2 = {**CUSTOMER, "id": "C-2"}


def ts(minute: int, hour: int = 22, day: int = 10) -> str:
    h = hour + minute // 60
    m = minute % 60
    d = day + h // 24
    h = h % 24
    return f"2026-12-{d:02d}T{h:02d}:{m:02d}:00+06:00"


def start_event(session: str, rules: list[dict] | None = None, balance: int = 100000, capacity: int = 5,
                gap_ms: int = 1500, accounts: list[dict] | None = None, default=("APPROVE", "NONE")) -> dict:
    return {
        "session_id": session, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
        "config": {
            "night_start": ts(0), "night_end": ts(0, hour=4, day=11), "hold_capacity_per_hour": capacity,
            "gap_timeout_ms": gap_ms,
            "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                                     {"account_id": "A-2", "customer_id": "C-2", "balance": balance}],
            "rules": {"version": "T", "default": {"decision": default[0], "reason": default[1]},
                      "rules": rules or []},
        },
    }


def rule(rid: str, compiled: dict, priority: int = 10, enabled: bool = True) -> dict:
    """A ruleset rule whose text is pre-seeded with `compiled`."""
    text = f"test rule {rid} :: " + json.dumps(compiled, sort_keys=True)
    compiler.seed(text, compiled)
    return {"id": rid, "priority": priority, "enabled": enabled, "text": text}


def cond_rule(when: dict, decision: str = "HOLD", reason: str = "ACCOUNT_TAKEOVER", freeze: bool = False,
              stop: bool = False) -> dict:
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def ev(session: str, seq: int, etype: str, minute: int, **fields) -> dict:
    e = {"session_id": session, "seq": seq, "type": etype, "ts": ts(minute), "received_at": ts(minute)}
    e.update(copy.deepcopy(fields))
    return e


def transfer(session: str, seq: int, minute: int, amount: int, account="A-1", customer=None, payee="X-1",
             first_seen=None, rail="NPSB", device="D-1", geo="Dhaka", **extra) -> dict:
    return ev(session, seq, "TRANSFER", minute, customer=customer or CUSTOMER, account_id=account, amount=amount,
              rail=rail, device_id=device, geo=geo,
              counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen}, **extra)


async def post(client, event) -> tuple[int, dict]:
    r = await client.post("/decide", content=json.dumps(event).encode() if not isinstance(event, (bytes, str))
                          else (event.encode() if isinstance(event, str) else event))
    return r.status_code, r.json()
