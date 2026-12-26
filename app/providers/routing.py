"""Provider resilience and incremental OpenAI SSE parsing."""

import json
import time

import httpx


class Circuit:
    def __init__(self, threshold=3, cooldown=30, clock=time.monotonic):
        self.threshold, self.cooldown, self.clock = threshold, cooldown, clock
        self.failures, self.opened, self.probing = 0, None, False

    def acquire(self):
        if self.opened is None:
            return True
        if self.clock() - self.opened < self.cooldown or self.probing:
            return False
        self.probing = True
        return True

    def success(self):
        self.failures, self.opened, self.probing = 0, None, False

    def failure(self):
        self.failures += 1
        if self.probing or self.failures >= self.threshold:
            self.opened = self.clock()
        self.probing = False

    def release(self):
        self.probing = False


def retryable(exc):
    return (
        isinstance(exc, (httpx.TransportError, RuntimeError))
        or isinstance(exc, httpx.HTTPStatusError)
        and (exc.response.status_code == 429 or exc.response.status_code >= 500)
    )


async def chunks(client, url, headers, payload):
    async with client.stream("POST", url, headers=headers, json=payload) as response:
        response.raise_for_status()
        data = []
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif not line and data:
                raw = "\n".join(data)
                data = []
                if raw == "[DONE]":
                    return
                obj = json.loads(raw)
                if "error" in obj:
                    raise RuntimeError("Upstream stream error")
                yield obj
        raise RuntimeError("Upstream stream ended without DONE")


def failure_reason(exc):
    """Expose only fixed categories and status codes, never upstream text."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        reason = {
            400: "request rejected, check model parameters and API key",
            401: "authentication failed, verify provider API key",
            403: "access denied, check project permissions and region",
            404: "model or endpoint unavailable, check model access",
            413: "request too large",
            422: "unsupported request parameters",
            429: "rate limit or quota reached",
        }.get(status, "provider service error" if status >= 500 else "request rejected")
        return f"HTTP {status}: {reason}"
    if isinstance(exc, httpx.TimeoutException):
        return "provider timed out"
    if isinstance(exc, httpx.TransportError):
        return "provider connection failed"
    return "invalid provider response"
