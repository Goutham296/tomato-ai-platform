import asyncio
import logging
import os
import sqlite3
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from contextvars import ContextVar

import httpx
from fastapi import FastAPI

from app.providers.routing import Circuit
from app.services import budget_ledger as ledger

DB = os.getenv("DB_PATH", "tomato.db")
PROVIDERS = {
    "groq": (
        os.getenv("GROQ_API_KEY", "").strip(),
        "https://api.groq.com/openai/v1",
        os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        0.059,
        0.079,
    ),
    "gemini": (
        os.getenv("GEMINI_API_KEY", "").strip(),
        "https://generativelanguage.googleapis.com/v1beta/openai",
        os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        0.025,
        0.21,
    ),
}
# Illustrative INR per 1K tokens; configure against actual provider tariffs.
for name, p in list(PROVIDERS.items()):
    PROVIDERS[name] = (
        *p[:3],
        float(os.getenv(name.upper() + "_INPUT_INR", p[3])),
        float(os.getenv(name.upper() + "_OUTPUT_INR", p[4])),
    )
queue = asyncio.Queue(maxsize=10000)
lock = asyncio.Lock()
breakers = defaultdict(Circuit)
cache = defaultdict(list)
semantic_cache = defaultdict(list)
latency = defaultdict(lambda: 1.0)
dropped = 0


worker_team = ContextVar("worker_team", default=None)


@asynccontextmanager
async def lifespan(app):
    from app.database.sqlite import db, init
    from app.workers.evaluation import eval_worker
    from app.workers.tracing import writer
    from app.services import shadow

    global queue, lock
    queue = asyncio.Queue(maxsize=10000)
    lock = asyncio.Lock()
    init()
    # Reuse a read-only transaction-free connection on the gateway event loop.
    app.state.auth_reader = sqlite3.connect(DB, timeout=10, isolation_level=None)
    app.state.auth_reader.row_factory = sqlite3.Row
    app.state.auth_reader_thread = threading.get_ident()
    app.state.auth_reader_path = DB
    app.state.ledger = ledger.BatchWriter(db)
    app.state.client = httpx.AsyncClient(timeout=25)
    task = asyncio.create_task(writer())
    worker = asyncio.create_task(eval_worker())
    shadow.initialize(app)
    shadow_worker = asyncio.create_task(shadow.worker())
    try:
        yield
    finally:
        worker.cancel()
        shadow_worker.cancel()
        await asyncio.gather(worker, shadow_worker, return_exceptions=True)
        if app.state.ledger.task:
            await app.state.ledger.task
        try:
            await asyncio.wait_for(queue.join(), 5)
        except asyncio.TimeoutError:
            logging.error("Trace shutdown timed out")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await app.state.client.aclose()
        app.state.auth_reader.close()
        app.state.auth_reader = None


app = FastAPI(title="Tomato AI Platform", lifespan=lifespan)
