import asyncio
import json
import logging
import os
import secrets
import time

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from jsonschema import SchemaError, ValidationError, validate

from app.core import runtime
from app.core.security import auth, team_header
from app.guardrails.redaction import clean
from app.guardrails.request_validation import usage, validate_chat
from app.providers.client import order_providers, upstream
from app.providers.routing import failure_reason, retryable
from app.services import budget_ledger as ledger
from app.services import experiments, shadow
from app.services import semantic_cache as semantic
from app.services.streaming import native_chat
from app.services.vectors import embed, similarity

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat(
    body: dict, authorization: str = Depends(team_header), x_tomato_chaos: str = Header(""),
    x_tomato_shadow: str = Header("")
):
    validate_chat(body)
    fmt = body.get("response_format", {})
    if "json_schema" in fmt or fmt.get("type") == "json_schema":
        from jsonschema import Draft202012Validator

        spec = fmt.get("json_schema")
        if not isinstance(spec, dict) or not isinstance(spec.get("schema"), dict):
            raise HTTPException(422, "Invalid schema")

        def local_only(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("$ref", "$dynamicRef", "$recursiveRef", "$schema", "$id"):
                        raise HTTPException(422, "Inline schemas only")
                    local_only(v)
            if isinstance(node, list):
                for v in node:
                    local_only(v)

        local_only(spec["schema"])
        try:
            Draft202012Validator.check_schema(spec["schema"])
        except SchemaError:
            raise HTTPException(422, "Invalid schema")
    if body.get("stream") and not body.get("response_format"):
        return await native_chat(body, authorization, x_tomato_chaos)
    team = auth(authorization)
    tid = team["id"]
    start = time.monotonic()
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
    }
    reserved = False
    estimate = 0
    est_tokens = 0
    repaired = False
    try:
        await runtime.app.state.ledger.submit(ledger.admit, team)
        if not isinstance(body.get("messages"), list) or not body["messages"]:
            raise HTTPException(400, "messages required")
        raw = json.dumps(body["messages"], ensure_ascii=False).lower()
        if any(str(t).lower() in raw for t in json.loads(team["topics"]) if t):
            raise HTTPException(400, "Blocked topic")
        body = clean(body)
        eval_provider = body.pop("tomato_eval_provider", None)
        names = order_providers(team["policy"], body.get("model", "auto"))
        trace["assigned"] = experiments.assign(tid, body, names, eval_provider, team.get("ab_gemini_percent"))
        if eval_provider is not None:
            if eval_provider not in names:
                raise HTTPException(422, "Invalid evaluation provider")
            names = [eval_provider]
        chaos = (
            x_tomato_chaos.removeprefix("fail-provider=")
            if os.getenv("ENABLE_EVAL_HOOKS", "").lower() == "true"
            else ""
        )
        if not names:
            raise HTTPException(503, "No configured providers")
        # Avoid caching tools, structured outputs, PII-bearing inputs and stochastic requests.
        eligible = (
            not body.get("tools")
            and not body.get("response_format")
            and "[PHONE]" not in str(body)
            and "[EMAIL]" not in str(body)
            and "[PAN]" not in str(body)
            and "[AADHAAR]" not in str(body)
            and body.get("temperature") == 0
            and not chaos
            and x_tomato_shadow.lower() != "true"
            and not trace["assigned"]
            and eval_provider is None
        )
        key = json.dumps(
            {k: v for k, v in body.items() if k not in ("stream", "stream_options")},
            sort_keys=True,
        )
        vector = embed(key)
        result = None
        if eligible:
            for expiry, k, v, r in runtime.cache[tid]:
                if (
                    expiry > time.monotonic()
                    and k == key
                    and similarity(vector, v) >= team["threshold"]
                ):
                    result = json.loads(r)
                    trace["cache_hit"] = True
                    break
        sig = semantic.signature(body) if eligible else None
        sv = None
        if sig and result is None:
            sig = (
                sig[0]
                + json.dumps(
                    [
                        names[0],
                        runtime.PROVIDERS[names[0]][2],
                        os.getenv("SEMANTIC_MODEL"),
                    ]
                ),
                sig[1],
            )
            try:
                sv = await asyncio.to_thread(semantic.vector, sig[1])
                for expiry, context, v, r in runtime.semantic_cache[tid]:
                    if (
                        expiry > time.monotonic()
                        and context == sig[0]
                        and semantic.score(sv, v) >= max(0.96, team["threshold"])
                    ):
                        result = json.loads(r)
                        trace["cache_hit"] = True
                        break
            except Exception:
                logging.warning("Semantic model unavailable; exact cache only")
        if result is None:
            est_tokens = len(key) + int(
                body.get("max_tokens", body.get("max_completion_tokens", 1024))
            )
            estimate = (
                est_tokens
                * max(max(runtime.PROVIDERS[n][3:]) for n in names)
                / 1000
                * 2
            )
            reserved = await runtime.app.state.ledger.submit(
                ledger.reserve, team, estimate, est_tokens * 2
            )
            if "max_completion_tokens" not in body:
                body.setdefault("max_tokens", 1024)
            failures = {}
            for i, n in enumerate(names):
                if chaos == n or not runtime.breakers[n].acquire():
                    failures[n] = "simulated outage" if chaos == n else "circuit open, retry after 30 seconds"
                    continue
                for attempt in range(2):
                    try:
                        t = time.monotonic()
                        result = await upstream(body, n, chaos)
                        runtime.latency[n] = 0.8 * runtime.latency[n] + 0.2 * (
                            time.monotonic() - t
                        )
                        runtime.breakers[n].success()
                        trace["provider"] = n
                        trace["fallback"] = i > 0

                        def account(r, provider=n):
                            a, b = usage(r.get("usage"), est_tokens)
                            trace["tokens"] += a + b
                            trace["inr"] += (
                                a * runtime.PROVIDERS[provider][3]
                                + b * runtime.PROVIDERS[provider][4]
                            ) / 1000

                        account(result)
                        schema = (
                            body.get("response_format", {})
                            .get("json_schema", {})
                            .get("schema")
                        )
                        if schema is not None:
                            try:
                                validate(
                                    json.loads(
                                        clean(result)["choices"][0]["message"][
                                            "content"
                                        ]
                                    ),
                                    schema,
                                )
                            except (ValidationError, ValueError, TypeError):
                                if repaired:
                                    raise HTTPException(502, "Schema repair exhausted")
                                repaired = True
                                repair = {
                                    **body,
                                    "messages": body["messages"]
                                    + [
                                        {
                                            "role": "user",
                                            "content": "Return valid JSON matching the requested schema exactly.",
                                        }
                                    ],
                                }
                                result = await upstream(repair, n, chaos)
                                account(result)
                                try:
                                    validate(
                                        json.loads(
                                            clean(result)["choices"][0]["message"][
                                                "content"
                                            ]
                                        ),
                                        schema,
                                    )
                                except (
                                    ValueError,
                                    TypeError,
                                    ValidationError,
                                    KeyError,
                                    IndexError,
                                ):
                                    raise HTTPException(502, "Schema repair exhausted")
                        break
                    except (
                        httpx.HTTPError,
                        RuntimeError,
                        ValidationError,
                        ValueError,
                        KeyError,
                    ) as exc:
                        failures[n] = failure_reason(exc)
                        if repaired:
                            raise HTTPException(502, "Schema repair failed")
                        result = None
                        if chaos != n:
                            if retryable(exc):
                                runtime.breakers[n].failure()
                            else:
                                runtime.breakers[n].release()
                        if (
                            not retryable(exc)
                            or chaos == n
                            or runtime.breakers[n].opened is not None
                        ):
                            break
                        if attempt == 0:
                            await asyncio.sleep(0.1 * 2**attempt)
                if result is not None:
                    break
            if result is None:
                detail = "; ".join(f"{name}: {reason}" for name, reason in failures.items())
                raise HTTPException(503, detail or "All providers unavailable")
            result = clean(result)
            if eligible and not trace["fallback"]:
                runtime.cache[tid] = [
                    (e, k, v, r)
                    for e, k, v, r in runtime.cache[tid]
                    if e > time.monotonic()
                ][-199:] + [
                    (time.monotonic() + team["ttl"], key, vector, json.dumps(result))
                ]
            if sig and sv is not None and not trace["fallback"]:
                runtime.semantic_cache[tid] = [
                    (e, k, v, r)
                    for e, k, v, r in runtime.semantic_cache[tid]
                    if e > time.monotonic()
                ][-199:] + [
                    (time.monotonic() + team["ttl"], sig[0], sv, json.dumps(result))
                ]
        if body.get("stream"):

            async def events():
                for choice in result["choices"]:
                    msg = choice["message"]
                    delta = {
                        k: v
                        for k, v in msg.items()
                        if k in ("role", "content", "tool_calls") and v is not None
                    }
                    if "tool_calls" in delta:
                        delta["tool_calls"] = [
                            {"index": i, **x} for i, x in enumerate(delta["tool_calls"])
                        ]
                    for d, finish in [
                        (delta, None),
                        ({}, choice.get("finish_reason", "stop")),
                    ]:
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "id": result.get("id", trace["id"]),
                                    "object": "chat.completion.chunk",
                                    "created": int(time.time()),
                                    "model": result.get("model", "auto"),
                                    "choices": [
                                        {
                                            "index": choice.get("index", 0),
                                            "delta": d,
                                            "finish_reason": finish,
                                        }
                                    ],
                                }
                            )
                            + "\n\n"
                        )
                if body.get("stream_options", {}).get("include_usage"):
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "id": result.get("id", trace["id"]),
                                "object": "chat.completion.chunk",
                                "created": int(time.time()),
                                "model": result.get("model", "auto"),
                                "choices": [],
                                "usage": result.get("usage", {}),
                            }
                        )
                        + "\n\n"
                    )
                yield "data: [DONE]\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")
        if (x_tomato_shadow.lower() == "true" and not chaos and eval_provider is None
                and runtime.worker_team.get() is None):
            trace["primary_ms"] = (time.monotonic() - start) * 1000
            shadow.offer(body, result, trace)
        return result
    except BaseException:
        trace["error"] = True
        raise
    finally:
        if reserved:
            await runtime.app.state.ledger.submit(
                ledger.settle, reserved, trace["inr"], trace["tokens"]
            )
        trace["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
        try:
            runtime.queue.put_nowait(trace)
        except asyncio.QueueFull:
            runtime.dropped += 1
