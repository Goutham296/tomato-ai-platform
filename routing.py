"""Provider resilience and incremental OpenAI SSE parsing."""

import asyncio, json, time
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
