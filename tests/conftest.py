import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import runtime


@pytest.fixture(autouse=True)
def isolate_tests(monkeypatch):
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.delenv(name)

    monkeypatch.setattr(
        runtime, "PROVIDERS", {n: (None, *v[1:]) for n, v in runtime.PROVIDERS.items()}
    )


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB", str(tmp_path / "gateway.db"))
    monkeypatch.setenv("ENABLE_EVAL_HOOKS", "true")
    monkeypatch.setattr(
        runtime,
        "PROVIDERS",
        {
            "groq": ("fake", "https://groq.test/v1", "g", 0.01, 0.01),
            "gemini": ("fake", "https://gemini.test/v1", "m", 0.02, 0.02),
        },
    )
    runtime.breakers.clear()
    runtime.cache.clear()

    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append((req.url.host, body))
        if body["messages"][0]["content"] == "fail" and req.url.host == "groq.test":
            return httpx.Response(429)
        if body.get("stream"):
            delta = (
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        }
                    ]
                }
                if body.get("tools")
                else {"content": "hello"}
            )
            events = [
                {
                    "id": "x",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                },
                {
                    "id": "x",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
                {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
            ]
            return httpx.Response(
                200,
                text="".join("data: " + json.dumps(e) + "\n\n" for e in events)
                + "data: [DONE]\n\n",
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                "id": "x",
                "model": body["model"],
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "hello"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        )

    with TestClient(runtime.app) as c:
        original = runtime.app.state.client
        mock = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        runtime.app.state.client = mock
        c.portal.call(original.aclose)
        key = c.post("/api/eval/team", json={}).json()["api_key"]
        yield c, {"Authorization": "Bearer " + key}, calls
