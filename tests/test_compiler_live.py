"""Live LLM translation accuracy over the corpus. Run: pytest -m live tests/test_compiler_live.py -s

Rules are sent in batches of 5 (like a ruleset), one batch every 7 s to stay within free-tier rate limits.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest

from app.rules import compiler, llm
from app.rules.compiler import normalize_cond

CORPUS = [json.loads(l) for l in (Path(__file__).parent / "compiler_corpus.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
BATCH = 5
PAUSE_S = 7.0

pytestmark = [pytest.mark.live, pytest.mark.skipif(not llm.available(), reason="no LLM key configured")]


def _expected(case):
    e = case["expected"]
    return {"when": normalize_cond(e["when"]), "decision": e["then"]["decision"], "reason": e["then"]["reason"],
            "freeze": e["then"]["freeze"], "stop": e["stop"]}


async def test_corpus_accuracy():
    compiler.clear_cache()
    loop = asyncio.get_running_loop()
    results, lat = [], []
    for start in range(0, len(CORPUS), BATCH):
        chunk = CORPUS[start:start + BATCH]
        t0 = time.perf_counter()
        got = await compiler.compile_many([c["text"] for c in chunk], loop.time() + llm.settings().compile_budget_s)
        lat.append(time.perf_counter() - t0)
        results += list(zip(chunk, got))
        await asyncio.sleep(PAUSE_S)
    wrong = []
    for c, g in results:
        g = {"error": str(g)} if isinstance(g, BaseException) else g
        if g != _expected(c):
            wrong.append((c["text"], _expected(c), g))
    for text, exp, got in wrong:
        print("\nTEXT:", text, "\nEXPECTED:", json.dumps(exp, ensure_ascii=False), "\nGOT:     ", json.dumps(got, ensure_ascii=False))
    acc = 1 - len(wrong) / len(CORPUS)
    print(f"\naccuracy {acc:.1%} ({len(CORPUS) - len(wrong)}/{len(CORPUS)}), batch latency min {min(lat):.2f}s max {max(lat):.2f}s")
    assert acc >= 0.95
