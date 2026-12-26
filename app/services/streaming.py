import asyncio
import json
import os
import secrets
import time

import httpx
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from app.core import runtime
from app.core.security import auth
from app.guardrails.redaction import clean
from app.guardrails.request_validation import usage
from app.guardrails.stream_redaction import Guard, redact
from app.providers.client import order_providers
from app.providers.routing import chunks, failure_reason, retryable
from app.services import budget_ledger as ledger
from app.services import experiments


async def native_chat(body, authorization, chaos_header):
    start = time.monotonic()
    team = auth(authorization)
    tid = team["id"]
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        raise HTTPException(400, "messages required")
    raw = json.dumps(body["messages"], ensure_ascii=False).lower()
    if any(str(t).lower() in raw for t in json.loads(team["topics"]) if t):
        raise HTTPException(400, "Blocked topic")
    body = clean(body)
    pinned = body.pop("tomato_eval_provider", None)
    names = order_providers(team["policy"], body.get("model", "auto"))
    assigned = experiments.assign(tid, body, names, pinned)
    if pinned is not None:
        if pinned not in names:
            raise HTTPException(422, "Invalid evaluation provider")
        names = [pinned]
    if not names:
        raise HTTPException(503, "No configured providers")
    chaos = (
        chaos_header.removeprefix("fail-provider=")
        if os.getenv("ENABLE_EVAL_HOOKS", "").lower() == "true"
        else ""
    )
    est_tokens = len(json.dumps(body)) + int(
        body.get("max_tokens", body.get("max_completion_tokens", 1024))
    )
    estimate = est_tokens * max(max(runtime.PROVIDERS[n][3:]) for n in names) / 1000 * 2
    await runtime.app.state.ledger.submit(ledger.admit, team)
    reserved = await runtime.app.state.ledger.submit(
        ledger.reserve, team, estimate, est_tokens * 2
    )
    trace = {
        "id": secrets.token_hex(12),
        "team": tid,
        "route": team["policy"],
        "provider": None,
        "tokens": 0,
        "inr": 0,
        "cache_hit": False,
        "fallback": False,
        "error": False,
        "assigned": assigned,
        "usage_reported": False,
    }
    provider_wait = 0.0

    async def pull(source):
        nonlocal provider_wait
        before = time.monotonic()
        try:
            return await anext(source)
        finally:
            provider_wait += time.monotonic() - before

    async def finish():
        await runtime.app.state.ledger.submit(
            ledger.settle, reserved, trace["inr"], trace["tokens"]
        )
        trace["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
        trace["upstream_wait_ms"] = round(provider_wait * 1000, 2)
        trace["gateway_ms"] = round(
            (time.monotonic() - start - provider_wait) * 1000, 2
        )
        try:
            runtime.queue.put_nowait(trace)
        except asyncio.QueueFull:
            runtime.dropped += 1

    source = None
    first = None
    chosen = None
    try:
        failures = {}
        for i, n in enumerate(names):
            if chaos == n or not runtime.breakers[n].acquire():
                failures[n] = "simulated outage" if chaos == n else "circuit open, retry after 30 seconds"
                continue
            p = runtime.PROVIDERS[n]
            payload = {
                **body,
                "model": p[2],
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if "max_completion_tokens" not in payload:
                payload.setdefault("max_tokens", 1024)
            for attempt in range(2):
                source = chunks(
                    runtime.app.state.client,
                    p[1] + "/chat/completions",
                    {"Authorization": "Bearer " + p[0]},
                    payload,
                )
                try:
                    first = await pull(source)
                    chosen = n
                    trace["provider"] = n
                    trace["fallback"] = i > 0
                    break
                except (
                    httpx.HTTPError,
                    RuntimeError,
                    ValueError,
                    StopAsyncIteration,
                ) as exc:
                    failures[n] = failure_reason(exc)
                    await source.aclose()
                    source = None
                    if retryable(exc):
                        runtime.breakers[n].failure()
                    else:
                        runtime.breakers[n].release()
                    if not retryable(exc) or runtime.breakers[n].opened is not None:
                        break
                    if attempt == 0:
                        await asyncio.sleep(0.1 * 2**attempt)
            if chosen:
                break
        if not chosen:
            detail = "; ".join(f"{name}: {reason}" for name, reason in failures.items())
            raise HTTPException(503, detail or "All providers unavailable")
    except BaseException:
        trace["error"] = True
        if source:
            await source.aclose()
        await finish()
        raise

    async def events():
        p = runtime.PROVIDERS[chosen]

        def event(obj):
            u = obj.get("usage")
            if u:
                a, b = usage(u, est_tokens)
                trace["tokens"] = a + b
                trace["inr"] = (a * p[3] + b * p[4]) / 1000
                trace["usage_reported"] = True
            if (
                not obj.get("choices")
                and u
                and not body.get("stream_options", {}).get("include_usage")
            ):
                return None
            return "data: " + json.dumps(clean(obj)) + "\n\n"

        try:
            guards = {}
            arguments = {}
            templates = {}
            size = 0

            async def incoming():
                yield first
                while True:
                    try:
                        obj = await pull(source)
                    except StopAsyncIteration:
                        return
                    yield obj

            def flush_fields(idx, base):
                delta = {}
                if idx in guards:
                    tail = guards.pop(idx).flush()
                    if tail:
                        delta["content"] = tail
                calls = []
                for key in list(arguments):
                    if key[0] == idx:
                        calls.append(
                            {
                                "index": key[1],
                                "function": {"arguments": redact(arguments.pop(key))},
                            }
                        )
                if calls:
                    delta["tool_calls"] = calls
                if delta:
                    return {
                        **base,
                        "choices": [
                            {"index": idx, "delta": delta, "finish_reason": None}
                        ],
                    }

            async for obj in incoming():
                size += len(json.dumps(obj))
                if size > 1000000:
                    raise RuntimeError("Stream exceeds safety limit")
                base = {k: v for k, v in obj.items() if k not in ("choices", "usage")}
                for choice in obj.get("choices", []):
                    d = choice.get("delta", {})
                    idx = choice.get("index", 0)
                    templates[idx] = base
                    if isinstance(d.get("content"), str):
                        d["content"] = guards.setdefault(idx, Guard()).feed(
                            d["content"]
                        )
                    for tool in d.get("tool_calls", []):
                        f = tool.get("function", {})
                        if isinstance(f.get("arguments"), str):
                            key = (idx, tool.get("index", 0))
                            arguments[key] = arguments.get(key, "") + f.pop("arguments")
                    if choice.get("finish_reason") is not None:
                        if d.get("content") or d.get("tool_calls"):
                            yield event(
                                {**base, "choices": [dict(choice, finish_reason=None)]}
                            )
                            choice["delta"] = {}
                        tail = flush_fields(idx, base)
                        if tail:
                            yield event(tail)
                out = event(obj)
                if out:
                    yield out
            for idx, base in templates.items():
                tail = flush_fields(idx, base)
                if tail:
                    yield event(tail)
            runtime.breakers[chosen].success()
            runtime.latency[chosen] = 0.8 * runtime.latency[chosen] + 0.2 * (
                time.monotonic() - start
            )
            yield "data: [DONE]\n\n"
        except Exception:
            trace["error"] = True
            runtime.breakers[chosen].failure()
            yield (
                "data: "
                + json.dumps(
                    {
                        "error": {
                            "message": "Upstream stream interrupted",
                            "type": "upstream_error",
                        }
                    }
                )
                + "\n\n"
            )
        finally:
            runtime.breakers[chosen].release()
            await source.aclose()
            if not trace["usage_reported"]:
                trace["tokens"] = est_tokens * 2
                trace["inr"] = estimate
            await finish()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
