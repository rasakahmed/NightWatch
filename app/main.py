"""Night Watch HTTP entry point: GET /health, POST /decide (raw body, no automatic validation)."""
from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import responses as R
from app import sequencer
from app.errors import ApiError
from app.validator import validate

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch.api")

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    t0 = time.perf_counter()
    sid = seq = etype = None
    try:
        raw = await request.body()
        ev = validate(raw, sequencer.get_session)
        sid, seq, etype = ev["session_id"], ev["seq"], ev["type"]
        status, body = await sequencer.submit(ev)
    except ApiError as exc:
        status, body = exc.status, exc.body()
    except Exception:  # never answer 500
        log.exception("unexpected error")
        status, body = 200, R.ack()
    ms = (time.perf_counter() - t0) * 1000
    log.info("decide session=%s seq=%s type=%s status=%d decision=%s %.0fms",
             sid, seq, etype, status, body.get("decision") or body.get("error"), ms)
    return JSONResponse(body, status_code=status)
