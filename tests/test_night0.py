import pytest

from scripts.replay_night import replay
from tests.conftest import night0, seed_night0


@pytest.mark.skipif(night0() is None, reason="Night 0 file not present (docs/ or problem_set/)")
async def test_night0_replay_seeded(client):
    night = night0()
    seed_night0(night)

    async def send(ev):
        import json, time
        t0 = time.perf_counter()
        r = await client.post("/decide", content=json.dumps(ev).encode())
        return r.status_code, r.json(), time.perf_counter() - t0

    n, errs, _ = await replay(night, send)
    assert n == len(night["deliveries"])
    assert errs == []
