"""Explicit, quota-accounted background comparison of public FAQ text."""
import asyncio
import time
from collections import deque
from difflib import SequenceMatcher

from fastapi import HTTPException

from app.core import runtime
from app.services.gateway_client import gateway_call

PREFIX = "Public FAQ: "


def initialize(app):
    app.state.shadow_queue = asyncio.Queue(maxsize=16)
    app.state.shadow_results = deque(maxlen=100)
    app.state.shadow_dropped = 0


def offer(body, result, trace):
    """Only mirror explicitly marked, short, non-tool public FAQ requests."""
    messages = body.get("messages", [])
    if len(messages) != 1 or messages[0].get("role") != "user":
        return
    question = messages[0].get("content")
    if (
        not isinstance(question, str)
        or not question.startswith(PREFIX)
        or len(question) > 240
        or any(mark in question for mark in ("[PHONE]", "[EMAIL]", "[PAN]", "[AADHAAR]"))
        or body.get("tools")
        or body.get("response_format")
        or body.get("stream")
        or trace["cache_hit"]
        or trace["fallback"]
    ):
        return
    primary = trace["provider"]
    candidate = next((n for n, p in runtime.PROVIDERS.items() if n != primary and p[0]), None)
    try:
        answer = result["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return
    if not candidate or not isinstance(answer, str):
        return
    job = (
        trace["id"], trace["team"], primary, candidate, question, answer[:8192],
        trace["inr"], round(trace.get("primary_ms", 0), 2),
    )
    try:
        runtime.app.state.shadow_queue.put_nowait(job)
    except asyncio.QueueFull:
        runtime.app.state.shadow_dropped += 1


async def worker():
    state = runtime.app.state
    while True:
        job = await state.shadow_queue.get()
        rid, tid, primary, candidate, question, answer, cost, primary_ms = job
        report = dict(trace_id=rid, team=tid, primary=primary, candidate=candidate,
                      primary_inr=cost, primary_ms=primary_ms)
        token = runtime.worker_team.set(tid)
        start = time.monotonic()
        try:
            response = await gateway_call("internal-eval", {
                "model": candidate, "tomato_eval_provider": candidate,
                "messages": [{"role": "user", "content": question}],
                "temperature": 0, "max_tokens": 256,
            })
            other = response["choices"][0]["message"]["content"]
            a, b = " ".join(answer.casefold().split()), " ".join(other[:8192].casefold().split())
            u = response.get("usage") or {}
            p = runtime.PROVIDERS[candidate]
            report.update(status="complete", exact_match=a == b,
                          text_similarity=round(SequenceMatcher(None, a, b).ratio(), 3),
                          candidate_inr=(u["prompt_tokens"] * p[3] + u["completion_tokens"] * p[4]) / 1000
                          if all(k in u for k in ("prompt_tokens", "completion_tokens")) else None)
        except HTTPException as exc:
            report.update(status="failed", http_status=exc.status_code)
        except Exception:
            report.update(status="failed")
        finally:
            report["candidate_ms"] = round((time.monotonic() - start) * 1000, 2)
            runtime.worker_team.reset(token)
            state.shadow_results.append(report)
            state.shadow_queue.task_done()


def summary():
    state = runtime.app.state
    return {"queued": state.shadow_queue.qsize(), "dropped": state.shadow_dropped,
            "comparisons": list(reversed(state.shadow_results))}
