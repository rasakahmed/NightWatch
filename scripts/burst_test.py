"""Burst test: N sessions in parallel, each firing 30 money-out events on one account concurrently
(shuffled arrival). Checks every answer equals the sequential result, latency < 8 s, JSON, no 5xx.

usage: python scripts/burst_test.py <base_url> [--sessions 5] [--events 30]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time

import httpx

CUSTOMER = {"id": "C-B", "segment": "GENERAL", "age_band": "36-45", "account_age_days": 900,
            "last_active_days": 2, "avg_monthly_out": 20000, "home_geo": "Khulna"}


def ts(sec: int) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"2026-12-10T{22 + h:02d}:{m:02d}:{s:02d}+06:00"


def night(sid: str, n: int, rng: random.Random) -> tuple[list[dict], list[int], int]:
    balance = 50000
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
             "config": {"night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-B", "customer_id": "C-B", "balance": balance}],
                        "rules": {"version": "burst", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
    events, amounts = [], []
    for i in range(n):
        seq = i + 2
        amount = rng.choice([1000, 2500, 4000, 7000])
        amounts.append(amount)
        kind = rng.choice(["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"])
        e = {"session_id": sid, "seq": seq, "type": kind, "ts": ts(seq * 10), "received_at": ts(seq * 10 + 1),
             "customer": CUSTOMER, "account_id": "A-B", "amount": amount}
        if kind == "TRANSFER":
            e.update(rail="NPSB", device_id="D-B", geo="Khulna",
                     counterparty={"account_id": "X-9", "bank": "B", "name": "N", "first_seen": "2026-01-01"})
        elif kind == "MFS_CASHOUT":
            e.update(agent_id="AG-1", geo="Khulna")
        elif kind == "CARD_TXN":
            e.update(card_id="K-1", merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS")
        else:
            e.update(biller_category="ELECTRICITY")
        events.append(e)
    # sequential expectation
    expected, avail = [], balance
    for a in amounts:
        if avail >= a:
            avail -= a
            expected.append(("APPROVE", avail))
        else:
            expected.append(("DECLINE", avail))
    return [start] + events, expected, balance


async def run_session(client: httpx.AsyncClient, sid: str, n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    events, expected, _ = night(sid, n, rng)
    errors: list[str] = []
    r = await client.post("/decide", json=events[0])
    if r.status_code != 200:
        return [f"{sid} SESSION_START {r.status_code} {r.text[:200]}"]
    body = events[1:]
    order = list(range(len(body)))
    rng.shuffle(order)

    async def one(i: int):
        t0 = time.perf_counter()
        resp = await client.post("/decide", json=body[i])
        return i, resp, time.perf_counter() - t0

    results = await asyncio.gather(*(one(i) for i in order))
    max_lat = 0.0
    for i, resp, lat in results:
        max_lat = max(max_lat, lat)
        if resp.status_code >= 500:
            errors.append(f"{sid} seq{i + 2}: HTTP {resp.status_code}")
            continue
        try:
            data = resp.json()
        except ValueError:
            errors.append(f"{sid} seq{i + 2}: non-JSON body")
            continue
        exp_dec, exp_bal = expected[i]
        if (data.get("decision"), data.get("balance_after")) != (exp_dec, exp_bal):
            errors.append(f"{sid} seq{i + 2}: expected {exp_dec}/{exp_bal}, got {data.get('decision')}/{data.get('balance_after')}")
        if lat > 8:
            errors.append(f"{sid} seq{i + 2}: latency {lat:.2f}s")
    print(f"{sid}: {len(results)} events, max latency {max_lat:.2f}s, {len(errors)} errors")
    end = {"session_id": sid, "seq": n + 2, "type": "SESSION_END", "ts": ts((n + 3) * 10), "received_at": ts((n + 3) * 10)}
    await client.post("/decide", json=end)
    return errors


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("--sessions", type=int, default=5)
    ap.add_argument("--events", type=int, default=30)
    args = ap.parse_args()
    stamp = int(time.time())
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"), timeout=15.0,
                                 limits=httpx.Limits(max_connections=200)) as client:
        t0 = time.perf_counter()
        errs = await asyncio.gather(*(run_session(client, f"S-BURST-{stamp}-{k}", args.events, k) for k in range(args.sessions)))
    flat = [e for es in errs for e in es]
    for e in flat:
        print("ERROR", e)
    print(f"{args.sessions} sessions x {args.events} events in {time.perf_counter() - t0:.2f}s -> {'PASS' if not flat else 'FAIL'}")
    return 0 if not flat else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
