# Night Watch

A real-time, stateful fraud rule engine for a fictional bank (BYTE CITY AI Hackathon, RUET CSE Fest 2K27).
A grader streams the events of many simulated "nights" to `POST /decide`. Every response is compared field by
field with the single correct answer, so the service is built for exactness and determinism first.

- `GET /health` (and `HEAD`) → `200 {"status":"ok"}`. It does not depend on state or the LLM.
- `POST /decide` takes one event as JSON and returns one decision as JSON.

## Architecture

```text
HTTP (FastAPI, raw body) ─► validator ─► sequencer ─► processor ─► ledger / rule engine ─► response
                                 │            │                         │
                           400s, no state   per-session ordering,    features (registry + engine),
                                            duplicates, gap timeout  built-ins, evaluator
                                                                      ▲
                     SESSION_START / RULES_UPDATE ─► compiler (deterministic outcome parse + LLM + checks + cache)
```

| Module | Responsibility |
|---|---|
| `app/main.py` | Routes. Reads the raw body itself (no Pydantic/422). Never answers 500. Logs one line per request. |
| `app/validator.py` | Every 400: `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`, with strict JSON types (bools are not ints, `15000.0` is not an int). |
| `app/sequencer.py` | Per-session ordering: slots by seq, one drainer task per session, gap timer, `STALE_SEQ`, `PAYLOAD_MISMATCH`, duplicate replay. |
| `app/processor.py` | Processes one event in seq order: non-money ACKs, ruleset (re)compilation, verdicts, money pipeline. |
| `app/ledger.py` | The decision pipeline (money in → frozen → funds → rules → hold capacity → freeze → apply), holds and verdicts. |
| `app/features/registry.py` | A declarative spec of every feature in the keyword table (types, key, filter, window, current-event inclusion). |
| `app/features/engine.py` | One generic evaluator for all registry rows over the night's history. |
| `app/features/builtins.py` | `account.balance`, `txn.*`, `counterparty.*`, plus a memoised fact lookup per event. |
| `app/rules/evaluator.py` | Strict operator semantics, rule ordering, stop flag, `combine()` policy, echoed facts. |
| `app/rules/compiler.py` | English → compiled rule, with a cache keyed by text hash. |
| `app/rules/llm.py`, `prompt.py` | Provider-agnostic LLM client (OpenAI, Anthropic, Gemini via httpx) and the static system prompt. |

## Design decisions

- **One process, all state in memory.** Run exactly one uvicorn worker on one machine. Nights live in a dict keyed
  by `session_id` and are fully isolated. A finished night is dropped 60 minutes after `SESSION_END`, so late
  duplicates can still be answered.
- **Sequencer.** asyncio is single-threaded, so nothing between two `await`s can interleave. Each session has one
  drainer *task* that processes `next_seq` while its slot is present. Request handlers only await a future, so a client
  disconnect cannot interrupt processing. When later seqs are buffered and `next_seq` is missing, a timer of
  `gap_timeout_ms` starts. When it fires, every missing seq up to the first buffered one is given up at once, and a
  late copy of a given-up seq gets `409 STALE_SEQ`. A seq that is still being processed (for example while a
  RULES_UPDATE compiles) is never treated as a gap.
- **Idempotency.** A slot stores the fingerprint (canonical JSON without `received_at`) and the final
  `(status, body)`. A duplicate gets exactly the stored answer, even after the rules changed; concurrent duplicates
  share one future. A 422 takes its seq's turn and is replayed; a 400 never creates a slot.
- **Facts.** `facts` lists every built-in and feature read by any enabled rule of the live ruleset, in
  evaluation order, with `null` for missing values. `event.*` fields and undefined names are never echoed.
- **Combination policy** (as clarified by the organisers): the strictest matched decision wins
  (DECLINE > HOLD > APPROVE). `reason_codes` holds only the reasons of matched rules whose decision is the winning
  one, in evaluation order, de-duplicated, with `NONE` dropped when another reason is present. `matched_rules` still
  lists every matched rule. It is isolated in `combine()` and `COMBINATION_POLICY`.
- **Compiler.** Decision, reason, freeze and stop are parsed deterministically from the fixed outcome words (quoted
  memo words are removed first). The LLM supplies only the condition tree. Its output is checked: every keyword is
  whitelisted or `undefined:<slug>`, every number appears in the text, every string is quoted in the text or is a
  published enum, feature windows match "N minutes", boundary words fit the operator, and nesting is at most 5.
  A failed check gets one retry with the errors. Results are cached by the sha256 of the text, so identical texts
  always compile to identical rules, and concurrent compiles of one text are deduplicated. All uncached rules of a
  ruleset go to the LLM in ONE request (failures are retried together in one more), within `COMPILE_BUDGET_S`;
  a 429/5xx gets one short retry. Only a total failure (LLM down, or no valid JSON) gives
  `422 COMPILATION_FAILED`.

## Run locally

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Windows; use .venv/bin on Linux/macOS
cp .env.example .env    # then put your key in .env (gitignored)
uvicorn app.main:app --port 8080
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `anthropic` | `openai`, `anthropic` or `gemini` |
| `LLM_MODEL` | per provider | e.g. `gpt-4.1`, `claude-opus-5-5` |
| `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_MODEL` | empty | comma-separated fallback models; primary and fallbacks are cycled until the budget runs out |
| `LLM_TIMEOUT_S` | `3.5` | per call (when a fallback exists) |
| `COMPILE_BUDGET_S` | `5.0` | hard budget for compiling a RULES_UPDATE ruleset |
| `START_COMPILE_BUDGET_S` | `6.5` | budget for SESSION_START (always sent alone) |
| `LLM_MAX_CONCURRENCY` | `16` | concurrent LLM calls |
| `OPENAI_REASONING_EFFORT` | empty | for `o*` / `gpt-5*` models |
| `GEMINI_THINKING_BUDGET` | empty | Gemini 2.x: empty = thinking off on Flash; a number sets the budget |
| `GEMINI_THINKING_LEVEL` | `low` | Gemini 3.x thinking level |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` | none | only from the environment or `.env`; never logged |

## Tests

```bash
pytest -q                                   # unit, sequencer, ledger, features, evaluator, compiler (offline), Night 0 (seeded)
pytest -m live tests/test_compiler_live.py -s   # live LLM accuracy over tests/compiler_corpus.jsonl (needs a key)
python scripts/replay_night.py <night.json> http://localhost:8080   # field-by-field diff against a running service
python scripts/burst_test.py http://localhost:8080                  # 5 sessions x 30 concurrent money events
```

The Night 0 file is read from `docs/` or `problem_set/`, both gitignored; that test is skipped when the file is absent.

## Deploy (Fly.io)

```bash
fly launch --no-deploy --copy-config        # once; the app name is in fly.toml
fly secrets set --stage GEMINI_API_KEY=... LLM_PROVIDER=gemini LLM_MODEL=gemini-3.8-flash LLM_FALLBACK_PROVIDER=gemini LLM_FALLBACK_MODEL=gemini-3.5-flash-lite,gemini-3.5-flash GEMINI_THINKING_LEVEL=low
fly deploy --ha=false                        # exactly one machine
fly scale count 1
```

`fly.toml` keeps one machine running (`auto_stop_machines = "off"`, `min_machines_running = 1`) and raises the
concurrency limits so bursts and requests held back for ordering are not queued by the proxy.
