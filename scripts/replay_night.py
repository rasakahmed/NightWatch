"""Replay a night JSON against a base URL and diff every graded field.

usage: python scripts/replay_night.py <night.json> <base_url> [--session-suffix X]

Deliveries are sent in file order. "seq" deliveries go one at a time; consecutive "ooo"
deliveries of the same block are sent concurrently, in listed order, ~50 ms apart.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Awaitable, Callable

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")

Sender = Callable[[dict], Awaitable[tuple[int, dict, float]]]


def groups(deliveries: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    for d in deliveries:
        if d.get("wave") == "seq" or not out or out[-1][0].get("wave") == "seq" \
                or out[-1][0].get("block") != d.get("block") or out[-1][0].get("wave") != d.get("wave"):
            out.append([d])
        else:
            out[-1].append(d)
    return out


def diff(expected_status: int, expected: dict, status: int, body: dict, where: str) -> list[str]:
    errs: list[str] = []
    if status != expected_status:
        errs.append(f"{where}.status: expected {expected_status}, got {status} body={body}")
        return errs
    if status != 200:
        if body.get("error") != expected.get("error"):
            errs.append(f"{where}.error: expected {expected.get('error')!r}, got {body.get('error')!r}")
        return errs
    for f in GRADED:
        if f in expected or f in body:
            if f == "balance_after" and f not in expected and body.get(f) is None:
                continue
            if body.get(f) != expected.get(f):
                errs.append(f"{where}.{f}: expected {expected.get(f)!r}, got {body.get(f)!r}")
    exp_facts = expected.get("facts") or {}
    got_facts = body.get("facts") or {}
    for k, v in exp_facts.items():
        if k not in got_facts:
            errs.append(f"{where}.facts.{k}: expected {v!r}, missing")
        elif got_facts[k] != v or type(got_facts[k]) is not type(v):
            errs.append(f"{where}.facts.{k}: expected {v!r}, got {got_facts[k]!r}")
    return errs


async def replay(night: dict, send: Sender, suffix: str = "", stagger: float = 0.05) -> tuple[int, list[str], float]:
    """Returns (checked deliveries, errors, max latency in seconds)."""
    errors: list[str] = []
    max_lat = 0.0
    count = 0

    def prep(d: dict) -> dict:
        ev = json.loads(json.dumps(d["event"]))
        if suffix and isinstance(ev, dict) and isinstance(ev.get("session_id"), str):
            ev["session_id"] += suffix
        return ev

    for group in groups(night["deliveries"]):
        async def one(i: int, d: dict):
            await asyncio.sleep(i * stagger)
            return d, await send(prep(d))

        results = await asyncio.gather(*(one(i, d) for i, d in enumerate(group)))
        for d, (status, body, lat) in results:
            count += 1
            max_lat = max(max_lat, lat)
            seq = d["event"].get("seq") if isinstance(d["event"], dict) else "?"
            errors += diff(d["status"], d["body"], status, body, f"seq{seq}#{count}")
    return count, errors, max_lat


def http_sender(base_url: str) -> tuple[Sender, Callable[[], Awaitable[None]]]:
    import httpx
    client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=10.0)

    async def send(ev: dict) -> tuple[int, dict, float]:
        t0 = time.perf_counter()
        r = await client.post("/decide", content=json.dumps(ev, ensure_ascii=False).encode("utf-8"),
                              headers={"content-type": "application/json"})
        lat = time.perf_counter() - t0
        try:
            body = r.json()
        except ValueError:
            body = {"_non_json": r.text[:200]}
        return r.status_code, body, lat

    return send, client.aclose


async def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("night")
    ap.add_argument("base_url")
    ap.add_argument("--session-suffix", default=f"-{int(time.time())}")
    args = ap.parse_args()
    with open(args.night, encoding="utf-8") as fh:
        night = json.load(fh)
    send, close = http_sender(args.base_url)
    try:
        n, errs, max_lat = await replay(night, send, args.session_suffix)
    finally:
        await close()
    for e in errs:
        print("DIFF", e)
    print(f"{n} deliveries, {len(errs)} diffs, max latency {max_lat:.2f}s -> {'PASS' if not errs else 'FAIL'}")
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
