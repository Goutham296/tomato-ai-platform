import json

from fastapi import APIRouter, Header, HTTPException

from app.core.security import auth
from app.database.sqlite import db
from app.services.gateway_client import gateway_call
from app.services.refund_service import refund_once

router = APIRouter()
ORDERS = {
    "T100": {"paid": True, "eligible": True, "amount": 499},
    "T101": {"paid": True, "eligible": False, "amount": 199},
}


@router.post("/api/refund")
async def refund(data: dict, authorization: str = Header("")):
    team = auth(authorization)
    key = authorization.removeprefix("Bearer ")
    if (
        not isinstance(data.get("question"), str)
        or not 0 < len(data["question"]) <= 4000
    ):
        raise HTTPException(422, "Invalid question")
    with db() as c:
        template = c.execute(
            "SELECT template FROM prompts WHERE name='refund' AND active=1"
        ).fetchone()[0]
    messages = [
        {
            "role": "system",
            "content": template.replace(
                "{question}", "Use tools; this is a mock refund simulation."
            ),
        },
        {"role": "user", "content": data["question"]},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                },
            },
        }
        for name, desc in [
            ("lookup_order", "Look up order"),
            ("simulate_refund", "Simulate eligible refund"),
        ]
    ]
    for _ in range(5):
        r = await gateway_call(
            key, {"model": "auto", "messages": messages, "tools": tools}
        )
        m = r["choices"][0]["message"]
        messages.append(m)
        if not m.get("tool_calls"):
            return {"answer": m.get("content")}
        for call in m["tool_calls"]:
            f = call["function"]
            try:
                args = json.loads(f["arguments"])
                oid = args["order_id"]
                if not isinstance(oid, str):
                    raise ValueError()
            except (ValueError, TypeError, KeyError):
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": '{"error":"invalid arguments"}',
                    }
                )
                continue
            order = ORDERS.get(oid)
            result = (
                order
                if f["name"] == "lookup_order"
                else refund_once(db, team["id"], oid, order)
                if f["name"] == "simulate_refund"
                else {"error": "unknown tool"}
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result),
                }
            )
    raise HTTPException(502, "Agent tool limit reached")
