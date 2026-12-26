import json
import re

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import auth, team_header
from app.database.sqlite import db
from app.services.gateway_client import gateway_call
from app.services.refund_service import refund_once

router = APIRouter()
ORDERS = {
    "T100": {"paid": True, "eligible": True, "amount": 499, "currency": "INR"},
    "T101": {"paid": True, "eligible": False, "amount": 199, "currency": "INR"},
}


# Only an explicit, single-order instruction can authorize a state change.
REFUND_COMMAND = re.compile(
    r"(?:please\s+)?(?:refund|(?:issue|process|simulate)\s+(?:a\s+)?refund\s+for"
    r"|i\s+(?:want|request)\s+a\s+refund\s+for)\s+"
    r"(?:my\s+)?(?:order\s+)?#?(T[0-9]+)[.!]?",
    re.IGNORECASE,
)


def order_status(team, oid):
    order = ORDERS.get(oid)
    if not order:
        return {"found": False}, f"Order {oid} was not found. Check the order ID."
    with db() as conn:
        refunded = conn.execute(
            "SELECT 1 FROM refunds WHERE team=? AND order_id=?", (team, oid)
        ).fetchone() is not None
    if refunded:
        answer = f"Order {oid} already has a simulated refund. No second refund was issued."
    elif not (order["paid"] and order["eligible"]):
        answer = f"Order {oid} is ineligible for a refund. No refund was issued."
    else:
        answer = (
            f"Order {oid} is eligible for a simulated refund of ₹{order['amount']}. "
            f'No refund was issued. To proceed, enter "Refund {oid}".'
        )
    return {**order, "found": True, "already_refunded": refunded}, answer


@router.post("/api/refund")
async def refund(data: dict, authorization: str = Depends(team_header)):
    team = auth(authorization)
    key = authorization.removeprefix("Bearer ")
    if (
        not isinstance(data.get("question"), str)
        or not 0 < len(data["question"]) <= 4000
    ):
        raise HTTPException(422, "Invalid question")
    question = data["question"].strip()
    ids = set(re.findall(r"\bT[0-9]+\b", question.upper()))
    if len(ids) != 1:
        return {"answer": "Please provide exactly one order ID, for example T100."}
    target = ids.pop()
    command = REFUND_COMMAND.fullmatch(question)
    allowed = bool(command and command[1].upper() == target)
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
    messages[0]["content"] += (
        " Use lookup_order first. Then call simulate_refund for an eligible order."
        if allowed else " Check status only. Do not issue a refund."
    )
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
        if allowed or name == "lookup_order"
    ]
    looked_up = False
    for _ in range(5):
        r = await gateway_call(
            key, {"model": "auto", "messages": messages, "tools": tools}
        )
        m = r["choices"][0]["message"]
        messages.append(m)
        if not m.get("tool_calls"):
            # The model cannot establish that a refund was written.
            return {"answer": order_status(team["id"], target)[1]}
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
            oid = oid.strip().upper()
            if oid != target:
                result = {"error": "order does not match request"}
            elif f["name"] == "lookup_order":
                result, answer = order_status(team["id"], oid)
                looked_up = True
                if not allowed or not result.get("eligible") or result["already_refunded"]:
                    return {"answer": answer}
            elif f["name"] == "simulate_refund" and allowed and looked_up:
                receipt = refund_once(db, team["id"], oid, ORDERS.get(oid))
                if receipt["simulated"]:
                    return {
                        "answer": (
                            f"Simulated refund of ₹{receipt['amount']} recorded for "
                            f"order {oid}. No money was transferred."
                        )
                    }
                return {"answer": order_status(team["id"], oid)[1]}
            else:
                result = {"error": "lookup required or action not authorized"}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result),
                }
            )
    raise HTTPException(502, "Agent tool limit reached")
