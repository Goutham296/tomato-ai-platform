import json
import os
import secrets

from fastapi import APIRouter, Header, HTTPException

from app.core import runtime
from app.core.security import admin, create_team, digest, hook, team_settings
from app.database.sqlite import db

router = APIRouter()


@router.post("/api/eval/team")
async def eval_team(data: dict):
    hook()
    async with runtime.lock:
        with db() as c:
            if c.execute("SELECT count(*) FROM teams").fetchone()[0] >= int(
                os.getenv("MAX_DEMO_TEAMS", "100")
            ):
                raise HTTPException(429, "Demo team capacity reached")
        return create_team(data)


@router.get("/api/eval/providers")
async def providers():
    hook()
    return {"providers": [n for n, p in runtime.PROVIDERS.items() if p[0]]}


@router.post("/api/teams")
async def teams(data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    return create_team(data)


@router.get("/health")
async def health():
    return {
        "status": "ok",
        "configured_providers": sum(bool(p[0]) for p in runtime.PROVIDERS.values()),
    }

def public_team(row):
    result = dict(row)
    result.pop("keyhash", None)
    result["budget_inr"] = result.pop("budget")
    result["blocked_topics"] = json.loads(result.pop("topics"))
    return result


@router.get("/api/teams")
def list_teams(x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        return {"teams": [public_team(row) for row in c.execute("SELECT * FROM teams ORDER BY id LIMIT 500")]}


@router.patch("/api/teams/{tid}")
async def update_team(tid: str, data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    fields = {"rpm", "budget_inr", "token_budget", "policy", "blocked_topics", "threshold", "ttl", "ab_gemini_percent"}
    if set(data) - fields:
        raise HTTPException(422, "Unknown team setting")
    async with runtime.lock:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
            if row is None:
                raise HTTPException(404, "Team not found")
            values = team_settings({**public_team(row), **data})
            c.execute("UPDATE teams SET rpm=?,budget=?,token_budget=?,policy=?,topics=?,threshold=?,ttl=?,ab_gemini_percent=? WHERE id=?", (*values, tid))
            updated = public_team(c.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone())
        runtime.cache.pop(tid, None)
        runtime.semantic_cache.pop(tid, None)
    return updated


@router.post("/api/teams/{tid}/rotate")
async def rotate_key(tid: str, x_admin_key: str = Header("")):
    admin(x_admin_key)
    key = "tm_" + secrets.token_urlsafe(24)
    async with runtime.lock:
        with db() as c:
            if not c.execute("UPDATE teams SET keyhash=? WHERE id=?", (digest(key), tid)).rowcount:
                raise HTTPException(404, "Team not found")
    return {"team_id": tid, "api_key": key}
