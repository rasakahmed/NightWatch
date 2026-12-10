# Night Watch

Real-time, stateful fraud rule engine for the BYTE CITY AI Hackathon (RUET CSE Fest 2K27).

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event and returns one decision.

Run locally:

```
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8080
```

(Full documentation follows in later milestones.)
