import json
import httpx
import pytest
from fastapi.testclient import TestClient
import app
from routing import Circuit


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "gateway.db"))
    monkeypatch.setenv("ENABLE_EVAL_HOOKS", "true")
    monkeypatch.setattr(
        app,
        "PROVIDERS",
        {
            "groq": ("fake", "https://groq.test/v1", "g", 0.01, 0.01),
            "gemini": ("fake", "https://gemini.test/v1", "m", 0.02, 0.02),
        },
    )
    app.breakers.clear()
    app.cache.clear()
    app.rates.clear()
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

    with TestClient(app.app) as c:
        original = app.app.state.client
        mock = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        app.app.state.client = mock
        c.portal.call(original.aclose)
        key = c.post("/api/eval/team", json={}).json()["api_key"]
        yield c, {"Authorization": "Bearer " + key}, calls


def request(c, h, **kw):
    return c.post(
        "/v1/chat/completions",
        headers=h,
        json={
            "model": "unknown",
            "messages": [{"role": "user", "content": "hi"}],
            **kw,
        },
    )


def test_nonstream(gateway):
    c, h, calls = gateway
    assert request(c, h).json()["choices"][0]["message"]["content"] == "hello"
    assert calls[0][0] == "groq.test"


def test_native_stream(gateway):
    c, h, calls = gateway
    r = request(c, h, stream=True, stream_options={"include_usage": True})
    assert (
        r.status_code == 200
        and "hello" in r.text
        and "[DONE]" in r.text
        and "prompt_tokens" in r.text
    )
    assert calls[0][1]["stream"] is True


def test_stream_tools(gateway):
    c, h, calls = gateway
    r = request(
        c,
        h,
        stream=True,
        tools=[
            {
                "type": "function",
                "function": {"name": "lookup", "parameters": {"type": "object"}},
            }
        ],
    )
    assert "tool_calls" in r.text and "lookup" in r.text


def test_chaos(gateway):
    c, h, calls = gateway
    r = request(c, {**h, "X-Tomato-Chaos": "fail-provider=groq"}, stream=True)
    assert r.status_code == 200 and calls[0][0] == "gemini.test"
    assert app.breakers["groq"].failures == 0


def test_retry_fallback(gateway):
    c, h, calls = gateway
    r = request(c, h, messages=[{"role": "user", "content": "fail"}], stream=True)
    assert r.status_code == 200
    assert [x[0] for x in calls] == ["groq.test", "groq.test", "gemini.test"]


def test_circuit():
    now = [0]
    b = Circuit(threshold=2, cooldown=5, clock=lambda: now[0])
    assert b.acquire()
    b.failure()
    assert b.acquire()
    b.failure()
    assert not b.acquire()
    now[0] = 6
    assert b.acquire()
    assert not b.acquire()
    b.success()
    assert b.acquire()


def test_bearer(gateway):
    c, h, _ = gateway
    assert request(c, {"Authorization": h["Authorization"][7:]}).status_code == 401
