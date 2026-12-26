"""Durable, team-isolated simulated refund state."""


def refund_once(db, team, oid, order):
    if not order or not order["paid"] or not order["eligible"]:
        return {"simulated": False, "reason": "ineligible_or_unknown"}
    with db() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO refunds(team,order_id) VALUES(?,?)", (team, oid)
        )
        return {
            "simulated": bool(cur.rowcount),
            "already_refunded": not bool(cur.rowcount),
            "amount": order["amount"],
        }
