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
    assert c.post(
        "/api/refund", headers=h, json={"question": "Refund T100"}
    ).json() == {"answer": "Done"}
    assert json.loads(calls[-1]["messages"][-1]["content"])["simulated"]


def test_refund_idempotency(gateway):
    c, h, _ = gateway
    team = auth(h["Authorization"])["id"]
    assert refund_once(connect_db, team, "T100", ORDERS["T100"])["simulated"]
    assert refund_once(connect_db, team, "T100", ORDERS["T100"])["already_refunded"]
    assert not refund_once(connect_db, team, "T101", ORDERS["T101"])["simulated"]
