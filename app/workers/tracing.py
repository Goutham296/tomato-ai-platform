import asyncio
import json
import logging
import time

from app.core import runtime
from app.database.sqlite import db


async def writer():
    while True:
        batch = [await runtime.queue.get()]
        await asyncio.sleep(0.01)
        while len(batch) < 200 and not runtime.queue.empty():
            batch.append(runtime.queue.get_nowait())
        try:
            await asyncio.to_thread(save_traces, batch)
        except Exception:
            logging.exception("Trace persistence failed")
            runtime.dropped += len(batch)
        finally:
            for _ in batch:
                runtime.queue.task_done()


def save_traces(batch):
    with db() as c:
        c.executemany(
            "INSERT INTO traces VALUES(?,?,?,?)",
            [(t["id"], t["team"], time.time(), json.dumps(t)) for t in batch],
        )
