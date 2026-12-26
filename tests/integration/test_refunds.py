import json

from app.agents.refund import ORDERS
from app.api import gateway as gateway_api
from app.core.security import auth
from app.database.sqlite import db as connect_db
from app.services.refund_service import refund_once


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

    monkeypatch.setattr(gateway_api, "upstream", reply)
    response = c.post(
        "/api/refund", headers=h, json={"question": "Refund T100"}
    ).json()
    assert "₹499 recorded" in response["answer"]
    assert json.loads(calls[-1]["messages"][-1]["content"])["eligible"]
    assert len(calls) == 2
    assert refund_once(connect_db, auth(h["Authorization"])["id"], "T100", ORDERS["T100"])["already_refunded"]


def test_refund_idempotency(gateway):
    c, h, _ = gateway
    team = auth(h["Authorization"])["id"]
    assert refund_once(connect_db, team, "T100", ORDERS["T100"])["simulated"]
    assert refund_once(connect_db, team, "T100", ORDERS["T100"])["already_refunded"]
    assert not refund_once(connect_db, team, "T101", ORDERS["T101"])["simulated"]


def test_refund_intent_and_order_binding(gateway, monkeypatch):
    from app.agents import refund as agent

    c, h, _ = gateway

    async def model(key, body):
        # Try to issue T100 even on a read-only request or a different order.
        calls = [
            {"id": name, "function": {"name": name, "arguments": '{"order_id":"T100"}'}}
            for name in ("lookup_order", "simulate_refund")
        ]
        if len(body["messages"]) > 2:
            calls = []
        message = {"role": "assistant", "tool_calls": calls, "content": "Refunded $499"}
        return {"choices": [{"message": message}]}

    monkeypatch.setattr(agent, "gateway_call", model)

    def ask(question):
        return c.post("/api/refund", headers=h, json={"question": question}).json()["answer"]

    assert "eligible for a simulated refund of ₹499" in ask("Can I refund order T100?")
    assert "No refund was issued" in ask("Do not refund T100")
    assert "ineligible" in ask("I want a refund for order T101")
    assert "not found" in ask("Please refund order T999.")
    assert "exactly one" in ask("Refund T100 and T101")
    with connect_db() as conn:
        assert conn.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0
    assert "₹499 recorded" in ask("I want a refund for order T100.")
    assert "No second refund" in ask("Refund T100")
    with connect_db() as conn:
        assert conn.execute("SELECT count(*) FROM refunds").fetchone()[0] == 1
