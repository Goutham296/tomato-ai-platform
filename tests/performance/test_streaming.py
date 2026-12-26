import asyncio
import concurrent.futures
import json

import httpx

from app.core import runtime
from app.database.sqlite import db as connect_db
from app.services import streaming
from tests.helpers import request


def test_stream_overhead(gateway, monkeypatch):
    c, h, _ = gateway

    async def stream(*args):
        await asyncio.sleep(0.04)
        yield {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}

    monkeypatch.setattr(streaming, "chunks", stream)

    async def bench():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=runtime.app), base_url="http://test"
        ) as client:

            async def run():
                r = await client.post(
                    "/v1/chat/completions",
                    headers=h,
                    json={
                        "stream": True,
                        "messages": [{"role": "user", "content": "hi"}],
                    },
                )
                assert "[DONE]" in r.text

            await asyncio.gather(*(run() for _ in range(50)))
            await runtime.queue.join()

    c.portal.call(bench)
    with connect_db() as db:
        rows = [json.loads(r[0]) for r in db.execute("select data from traces")]
    assert len(rows) == 50
    for field in ["gateway_ms", "upstream_wait_ms", "latency_ms"]:
        print(field, "p95", sorted(r[field] for r in rows)[47])


def test_fifty_mock_streams(gateway):
    import time

    c, h, _ = gateway

    def run(_):
        start = time.perf_counter()
        r = request(c, h, stream=True, max_tokens=8)
        return r.status_code, "[DONE]" in r.text, (time.perf_counter() - start) * 1000

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
        results = list(pool.map(run, range(50)))
    assert all(status == 200 and done for status, done, _ in results)
    times = sorted(t for _, _, t in results)
    print(
        "50 mock stream requests: p50=%.2fms p95=%.2fms (end-to-end, not gateway overhead)"
        % (times[24], times[47])
    )
