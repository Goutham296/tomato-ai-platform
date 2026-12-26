import json
import httpx
import pytest
import app
from test_gateway import gateway, request


@pytest.mark.parametrize("value", [-1, 0, "bad", 9000, True])
def test_bad_tokens(gateway, value):
    c, h, _ = gateway
    assert request(c, h, max_tokens=value).status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"rpm": "bad"},
        {"rpm": 999999},
        {"budget_inr": 999999},
        {"blocked_topics": "bad"},
    ],
)
def test_bad_team(gateway, body):
    c, _, _ = gateway
    assert c.post("/api/eval/team", json=body).status_code == 422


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

    old = app.app.state.client
    app.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.portal.call(old.aclose)
    r = request(c, h, stream=True)
    assert (
        r.status_code == 200
        and "[PHONE]" in r.text
        and "[EMAIL]" in r.text
        and "98765" not in r.text
    )


def test_missing_usage(gateway):
    c, h, _ = gateway
    old = app.app.state.client
    app.app.state.client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"choices": [{"message": {"content": "hello"}}]}
            )
        )
    )
    c.portal.call(old.aclose)
    assert request(c, h).status_code == 200
    with app.db() as db:
        assert db.execute("select spent from teams").fetchone()[0] > 0


def test_team_cap(gateway, monkeypatch):
    c, _, _ = gateway
    monkeypatch.setenv("MAX_DEMO_TEAMS", "1")
    assert c.post("/api/eval/team", json={}).status_code == 429
