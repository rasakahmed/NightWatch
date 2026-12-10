"""Night Watch HTTP entry point (skeleton: plain ACK for every event)."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


@app.api_route("/health", methods=["GET", "HEAD"])
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    await request.body()
    return JSONResponse(ACK)
