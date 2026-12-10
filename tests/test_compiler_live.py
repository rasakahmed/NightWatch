"""Live LLM translation accuracy over the corpus. Run: pytest -m live tests/test_compiler_live.py -s"""
import asyncio
import json
import time
from pathlib import Path

import pytest

from app.rules import compiler, llm
from app.rules.compiler import normalize_cond

CORPUS = [json.loads(l) for l in (Path(__file__).parent / "compiler_corpus.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

pytestmark = [pytest.mark.live, pytest.mark.skipif(not llm.available(), reason="no LLM key configured")]


def _expected(case):
    e = case["expected"]
    return {"when": normalize_cond(e["when"]), "decision": e["then"]["decision"], "reason": e["then"]["reason"],
            "freeze": e["then"]["freeze"], "stop": e["stop"]}


async def test_corpus_accuracy():
    compiler.clear_cache()
    sem = asyncio.Semaphore(8)
    lat = []

    async def one(case):
        async with sem:
            t0 = time.perf_counter()
            try:
                got = await compiler.compile_text(case["text"])
            except Exception as exc:  # noqa: BLE001
                got = {"error": str(exc)}
            lat.append(time.perf_counter() - t0)
            return case, got

    results = await asyncio.gather(*(one(c) for c in CORPUS))
    wrong = [(c["text"], _expected(c), g) for c, g in results if g != _expected(c)]
    for text, exp, got in wrong:
        print("\nTEXT:", text, "\nEXPECTED:", json.dumps(exp, ensure_ascii=False), "\nGOT:     ", json.dumps(got, ensure_ascii=False))
    acc = 1 - len(wrong) / len(CORPUS)
    lat.sort()
    print(f"\naccuracy {acc:.1%} ({len(CORPUS) - len(wrong)}/{len(CORPUS)}), latency p50 {lat[len(lat)//2]:.2f}s max {lat[-1]:.2f}s")
    assert acc >= 0.95
