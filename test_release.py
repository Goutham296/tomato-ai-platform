import json, time, httpx, pytest, app, asyncio
from test_gateway import gateway, request


def test_domain_cache(gateway):
    c, h, calls = gateway
    for text in [
        "Explain shipping fees",
        "Describe delivery costs",
        "Explain delivery times",
        "Explain delivery costs in Hyderabad",
        "Explain shipping fees",
    ]:
        assert (
            request(
                c,
                h,
                temperature=0,
                messages=[dict(role="user", content="Public FAQ: " + text)],
            ).status_code
            == 200
        )
    assert len(calls) == 3


def test_expiry(gateway):
    c, h, calls = gateway
    k = c.post("/api/eval/team", json={"ttl": 0}).json()["api_key"]
    for _ in range(2):
        request(
            c,
            {"Authorization": "Bearer " + k},
            temperature=0,
            messages=[dict(role="user", content="Public FAQ: delivery")],
        )
    assert len(calls) == 2


def test_invalid_schema(gateway):
    c, h, calls = gateway
    for schema in [{"type": "wrong"}, {"$ref": "external"}, None]:
        assert (
            request(
                c, h, response_format={"json_schema": {"schema": schema}}
            ).status_code
            == 422
        )
    assert not calls


def test_one_repair(gateway):
    c, h, calls = gateway
    assert (
        request(
            c, h, response_format={"json_schema": {"schema": {"type": "object"}}}
        ).status_code
        == 502
    )
    assert len(calls) == 2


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

    monkeypatch.setattr(app, "chunks", stream)
    lines = request(c, h, stream=True).text.splitlines()
    assert (
        "".join(
            json.loads(x[6:])["choices"][0]["delta"].get("content", "")
            for x in lines
            if x.startswith("data: {")
        )
        == "one two three four five"
    )


def test_control(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "test")
    a = {**h, "X-Admin-Key": "test"}
    assert c.get("/api/prompts/refund").status_code == 401
    for n in [2, 1]:
        assert c.post(f"/api/prompts/refund/{n}/promote", headers=a).is_success
        assert [
            i["version"]
            for i in c.get("/api/prompts/refund", headers=a).json()["versions"]
            if i["active"]
        ] == [n]
    assert c.post(
        "/api/datasets/demo",
        headers=a,
        json={"items": [{"question": "hi", "expected": "hello"}]},
    ).is_success
    rid = c.post("/api/runs", headers=a, json={"dataset": "demo"}).json()["run_id"]
    for _ in range(100):
        result = c.get("/api/runs/" + rid, headers=a).json()
        if result["status"] != "running":
            break
        time.sleep(0.03)
    assert result["status"] == "complete" and len(result["results"]) == 4


def test_resume(gateway):
    c, h, calls = gateway
    plan = dict(
        items=[dict(question="hi", expected="hello")],
        versions=[[1, "{question}"], [2, "{question}"]],
        models=[["groq", "g"]],
    )
    with app.db() as db:
        db.execute("INSERT INTO runs VALUES('resume','running','[{}]')")
        db.execute(
            "INSERT INTO jobs VALUES('resume',?,?)",
            (app.auth(h["Authorization"])["id"], json.dumps(plan)),
        )
    for _ in range(100):
        with app.db() as db:
            state = db.execute("SELECT status FROM runs WHERE id='resume'").fetchone()[
                0
            ]
        if state != "running":
            break
        time.sleep(0.03)
    assert state == "complete" and len(calls) == 1


def test_refund_gateway(gateway, monkeypatch):
    c, h, calls = gateway

    async def reply(body, n, chaos):
        calls.append(body)
        m = {"role": "assistant", "content": "Done"}
        if len(calls) <= 2:
            m.update(
                content=None,
                tool_calls=[
                    dict(
                        id=str(len(calls)),
                        type="function",
                        function=dict(
                            name=["lookup_order", "simulate_refund"][len(calls) - 1],
                            arguments='{"order_id":"T100"}',
                        ),
                    )
                ],
            )
        return {"choices": [{"message": m}]}

    monkeypatch.setattr(app, "upstream", reply)
    assert c.post(
        "/api/refund", headers=h, json={"question": "Refund T100"}
    ).json() == {"answer": "Done"}
    assert json.loads(calls[-1]["messages"][-1]["content"])["simulated"]


def test_stream_overhead(gateway, monkeypatch):
    c, h, _ = gateway

    async def stream(*args):
        await asyncio.sleep(0.04)
        yield {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}

    monkeypatch.setattr(app, "chunks", stream)

    async def bench():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app.app), base_url="http://test"
        ) as client:

            async def run():
                r = await client.post(
                    "/v1/chat/completions",
                    headers=h,
                    json={
                        "stream": True,
                        "messages": [{"role": "user", "content": "hi"}],
                    },
                )
                assert "[DONE]" in r.text

            await asyncio.gather(*(run() for _ in range(50)))
            await app.queue.join()

    c.portal.call(bench)
    with app.db() as db:
        rows = [json.loads(r[0]) for r in db.execute("select data from traces")]
    assert len(rows) == 50
    for field in ["gateway_ms", "upstream_wait_ms", "latency_ms"]:
        print(field, "p95", sorted(r[field] for r in rows)[47])


def test_hindi_digits():
    assert app.redact("मोबाइल ९८७६५ ४३२१०") == "मोबाइल [PHONE]"


def test_batch_isolation(gateway):
    import ledger

    c, h, _ = gateway
    team = app.auth(h["Authorization"])

    async def run():
        submit = app.app.state.ledger.submit
        ids = await asyncio.gather(
            *(submit(ledger.reserve, team, 40, 10) for _ in range(5)),
            return_exceptions=True,
        )
        assert sum(isinstance(i, str) for i in ids) == 2
        assert all(i.status_code == 429 for i in ids if not isinstance(i, str))

    c.portal.call(run)
