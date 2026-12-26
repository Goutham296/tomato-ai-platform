import json
from datetime import datetime, timedelta, timezone

from app.core import runtime
from app.database.sqlite import db
from tests.helpers import request


def test_team_admin(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture-admin")
    admin = {"X-Admin-Key": "fixture-admin"}
    assert c.get("/api/teams").status_code == 401
    listing = c.get("/api/teams", headers=admin).json()["teams"]
    team = listing[0]["id"]
    assert "keyhash" not in listing[0] and "api_key" not in listing[0]
    path = "/api/teams/" + team
    assert c.patch(path, json={"rpm": 2}).status_code == 401
    assert c.patch(path, headers=admin, json={"spent": 0}).status_code == 422
    assert c.patch(path, headers=admin, json={"ab_gemini_percent": 101}).status_code == 422
    response = c.patch(path, headers=admin, json={"rpm": 4, "budget_inr": 22,
        "token_budget": 10000, "policy": "fastest", "ab_gemini_percent": 100,
        "blocked_topics": ["forbidden"], "ttl": 0, "threshold": 0.98})
    assert response.status_code == 200
    updated = response.json()
    assert updated["budget_inr"] == 22 and updated["policy"] == "fastest"
    assert updated["ab_gemini_percent"] == 100
    assert request(c, h, model="auto").is_success
    assert calls[-1][0] == "gemini.test"
    assert request(c, h, messages=[{"role": "user", "content": "forbidden"}]).status_code == 400
    assert c.post(path + "/rotate").status_code == 401
    rotated = c.post(path + "/rotate", headers=admin).json()
    assert request(c, h).status_code == 401
    assert request(c, {"Authorization": "Bearer " + rotated["api_key"]}).is_success
    c.portal.call(runtime.queue.join)
    assert c.get("/api/metrics", headers=admin).json()["experiments"]["gemini"]["requests"] >= 1


def test_shadow_is_opt_in_and_charged(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture-admin")
    msg = [{"role": "user", "content": "Public FAQ: Explain shipping fees"}]
    assert request(c, h, model="auto", messages=msg, max_tokens=128).is_success
    assert len(calls) == 1
    assert request(c, {**h, "X-Tomato-Shadow": "true"}, model="auto", messages=msg, max_tokens=128).is_success
    c.portal.call(runtime.app.state.shadow_queue.join)
    c.portal.call(runtime.queue.join)
    assert [host for host, _ in calls] == ["groq.test", "groq.test", "gemini.test"]
    report = c.get("/api/metrics", headers={"X-Admin-Key": "fixture-admin"}).json()["shadow"]["comparisons"][0]
    assert report["status"] == "complete" and report["text_similarity"] == 1.0
    assert report["candidate"] == "gemini" and report["candidate_inr"] > 0
    assert "answer" not in report and "question" not in report
    with db() as con:
        assert con.execute("SELECT tokens FROM teams").fetchone()[0] == 15


def test_shadow_skips_sensitive_and_streams(gateway):
    c, h, calls = gateway
    headers = {**h, "X-Tomato-Shadow": "true"}
    for question in ("My account data", "Public FAQ: email test@example.com"):
        assert request(c, headers, messages=[{"role":"user","content":question}]).is_success
    assert request(c, headers, stream=True, messages=[{"role":"user","content":"Public FAQ: Shipping"}]).is_success
    c.portal.call(runtime.app.state.shadow_queue.join)
    assert len(calls) == 3
    assert not runtime.app.state.shadow_results


def test_shadow_budget_denial(gateway):
    c, h, calls = gateway
    # The second call will fail RPM admission rather than spend quota.
    key = c.post("/api/eval/team", json={"rpm":1}).json()["api_key"]
    assert request(c, {"Authorization":"Bearer " + key, "X-Tomato-Shadow":"true"},
                   messages=[{"role":"user","content":"Public FAQ: Shipping"}], max_tokens=128).is_success
    c.portal.call(runtime.app.state.shadow_queue.join)
    assert len(calls) == 1
    assert runtime.app.state.shadow_results[0]["http_status"] == 429


def test_yesterday_metrics(gateway, monkeypatch):
    c, _, _ = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture-admin")
    ist = timezone(timedelta(hours=5, minutes=30))
    today = datetime.now(ist).replace(hour=0, minute=0, second=0, microsecond=0)
    with db() as con:
        con.executemany("INSERT INTO traces VALUES(?,?,?,?)", [
            ("a", "first", (today-timedelta(hours=4)).timestamp(), json.dumps({"inr": 2})),
            ("b", "second", (today-timedelta(hours=6)).timestamp(), json.dumps({"inr": 3})),
            ("c", "first", today.timestamp(), json.dumps({"inr": 100})),
        ])
    assert c.get("/api/metrics/yesterday").status_code == 401
    report = c.get("/api/metrics/yesterday", headers={"X-Admin-Key":"fixture-admin"}).json()
    assert report["top_team"] == "second" and report["estimated_inr"] == 3


def test_mcp_tool(monkeypatch):
    import pytest
    pytest.importorskip("mcp")
    from scripts import mcp_server
    import asyncio

    async def fake(path):
        assert path == "/api/metrics/yesterday"
        return {"top_team":"demo","estimated_inr": 3}

    monkeypatch.setattr(mcp_server, "query", fake)
    assert asyncio.run(mcp_server.top_spending_team_yesterday())["top_team"] == "demo"


def test_mcp_stdio_protocol():
    import asyncio
    import sys
    import pytest

    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def smoke():
        async with stdio_client(StdioServerParameters(command=sys.executable,
                args=["scripts/mcp_server.py"])) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                assert {tool.name for tool in result.tools} == {
                    "health", "usage", "routing_metrics", "top_spending_team_yesterday",
                }
    asyncio.run(asyncio.wait_for(smoke(), timeout=15))
