"""Bounded input validation and conservative accounting for the demo."""

import math

from fastapi import HTTPException


def number(data, key, default, maximum, integer=False):
    v = data.get(key, default)
    if (
        isinstance(v, bool)
        or not isinstance(v, (int, float))
        or not math.isfinite(v)
        or not 0 <= v <= maximum
        or (integer and not isinstance(v, int))
    ):
        raise HTTPException(422, f"Invalid {key}")
    return v


def validate_chat(body):
    for k in ("max_tokens", "max_completion_tokens"):
        if k in body:
            if number(body, k, 1024, 8192, True) == 0:
                raise HTTPException(422, "Token limit must be positive")
    if "max_tokens" in body and "max_completion_tokens" in body:
        raise HTTPException(422, "Specify one token limit")
    messages = body.get("messages")
    if (
        not isinstance(messages, list)
        or not messages
        or len(messages) > 100
        or any(not isinstance(m, dict) for m in messages)
    ):
        raise HTTPException(422, "Invalid messages")
    import json

    if len(json.dumps(body)) > 100000:
        raise HTTPException(413, "Request too large")
    for k in ("stream_options", "response_format"):
        if k in body and not isinstance(body[k], dict):
            raise HTTPException(422, f"Invalid {k}")


def usage(u, estimate):
    if isinstance(u, dict) and all(
        type(u.get(k)) is int and u[k] >= 0
        for k in ("prompt_tokens", "completion_tokens")
    ):
        return u["prompt_tokens"], u["completion_tokens"]
    return estimate, estimate
