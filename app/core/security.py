import hashlib
import json
import os
import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer

from app.core import runtime
from app.database.sqlite import db
from app.guardrails.request_validation import number


team_bearer = HTTPBearer(
    scheme_name="TeamKey",
    description="Paste the team API key alone. Do not use a provider or admin key.",
    auto_error=False,
)


def team_header(request: Request, _credentials=Depends(team_bearer)):
    # Keep the gateway's own authentication and error responses authoritative.
    return request.headers.get("authorization", "")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def create_team(data):
    key = "tm_" + secrets.token_urlsafe(24)
    tid = secrets.token_hex(8)
    policy = data.get("policy", "cheapest")
    threshold = number(data, "threshold", 0.96, 1)
    ttl = number(data, "ttl", 300, 86400, True)
    rpm = number(data, "rpm", 60, 120, True)
    budget = number(data, "budget_inr", 100, 500)
    tokens = number(data, "token_budget", 1000000, 2000000, True)
    topics = data.get("blocked_topics", [])
    if (
        not isinstance(topics, list)
        or len(topics) > 50
        or any(not isinstance(t, str) or len(t) > 200 for t in topics)
    ):
        raise HTTPException(422, "Invalid blocked_topics")
    if (
        policy not in ("cheapest", "fastest", "best quality")
        or not 0 <= threshold <= 1
        or ttl < 0
    ):
        raise HTTPException(400, "Invalid policy/cache settings")
    with db() as c:
        c.execute(
            "INSERT INTO teams VALUES(?,?,?,?,?,0,0,?,?,?,?)",
            (
                tid,
                digest(key),
                rpm,
                budget,
                tokens,
                policy,
                json.dumps(data.get("blocked_topics", [])),
                threshold,
                ttl,
            ),
        )
    return {"api_key": key, "team_id": tid}


def auth(header):
    if runtime.worker_team.get() and header == "Bearer internal-eval":
        with db() as c:
            row = c.execute(
                "SELECT * FROM teams WHERE id=?", (runtime.worker_team.get(),)
            ).fetchone()
        if not row:
            raise HTTPException(401, "Unknown evaluation team")
        return dict(row)
    if not header or not header.startswith("Bearer "):
        raise HTTPException(401, "Invalid API key")
    with db() as c:
        r = c.execute(
            "SELECT * FROM teams WHERE keyhash=?",
            (digest((header or "").removeprefix("Bearer ")),),
        ).fetchone()
    if not r:
        raise HTTPException(401, "Invalid API key")
    return dict(r)


def admin(header):
    if not os.getenv("ADMIN_KEY") or not secrets.compare_digest(
        header or "", os.environ["ADMIN_KEY"]
    ):
        raise HTTPException(401, "Admin key required")


def hook():
    if os.getenv("ENABLE_EVAL_HOOKS", "false").lower() != "true":
        raise HTTPException(404)
