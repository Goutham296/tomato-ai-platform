import json

import httpx

from app.core import runtime
from app.services import streaming
from tests.helpers import request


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


def test_stream_pin(gateway):
    c, h, calls = gateway
    assert request(c, h, stream=True, tomato_eval_provider="gemini").status_code == 200
    assert calls[0][0] == "gemini.test" and "tomato_eval_provider" not in calls[0][1]


def test_final_delta(gateway, monkeypatch):
    c, h, _ = gateway

    async def stream(*args):
        yield {
            "choices": [
                {
                    "delta": {"content": "one two three four five"},
                    "finish_reason": "stop",
                }
            ]
        }

    monkeypatch.setattr(streaming, "chunks", stream)
    lines = request(c, h, stream=True).text.splitlines()
    assert (
        "".join(
            json.loads(x[6:])["choices"][0]["delta"].get("content", "")
            for x in lines
            if x.startswith("data: {")
        )
        == "one two three four five"
    )


def test_split_pii(gateway):
    c, h, _ = gateway

    def handler(req):
        chunks = [
            {"choices": [{"index": 0, "delta": {"content": x}}]}
            for x in ["Call 98765", "43210 or a@", "example.com"]
        ]
        return httpx.Response(
            200,
            text="".join("data: " + json.dumps(x) + "\n\n" for x in chunks)
            + "data: [DONE]\n\n",
        )

    old = runtime.app.state.client
    runtime.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.portal.call(old.aclose)
    r = request(c, h, stream=True)
    assert (
        r.status_code == 200
        and "[PHONE]" in r.text
        and "[EMAIL]" in r.text
        and "98765" not in r.text
    )
