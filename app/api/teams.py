import os

from fastapi import APIRouter, Header, HTTPException

from app.core import runtime
from app.core.security import admin, create_team, hook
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
