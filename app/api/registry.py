import json
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException

from app.core import runtime
from app.core.security import admin, auth, team_header
from app.database.sqlite import db

router = APIRouter()


@router.post("/api/prompts/{name}/{version}")
async def prompt(name: str, version: int, data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        if (
            not isinstance(data.get("template"), str)
            or not 0 < len(data["template"]) <= 10000
        ):
            raise HTTPException(422, "Invalid template")
        if c.execute(
            "SELECT 1 FROM prompts WHERE name=? AND version=?", (name, version)
        ).fetchone():
            raise HTTPException(409, "Version exists")
        c.execute(
            "INSERT INTO prompts VALUES(?,?,?,0)", (name, version, data["template"])
        )
    return {"ok": True}


@router.post("/api/prompts/{name}/{version}/promote")
async def promote(name: str, version: int, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        if not c.execute(
            "SELECT 1 FROM prompts WHERE name=? AND version=?", (name, version)
        ).fetchone():
            raise HTTPException(404)
        c.execute("UPDATE prompts SET active=(version=?) WHERE name=?", (version, name))
    return {"ok": True}


@router.post("/api/datasets/{name}")
async def dataset(name: str, data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    items = data.get("items")
    if (
        not isinstance(items, list)
        or not 1 <= len(items) <= 100
        or any(
            not isinstance(i, dict)
            or any(
                not isinstance(i.get(k), str) or not 0 < len(i[k]) <= 4000
                for k in ("question", "expected")
            )
            for i in items
        )
    ):
        raise HTTPException(422, "Invalid dataset")
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO datasets VALUES(?,?)", (name, json.dumps(items))
        )
    return {"ok": True}


@router.post("/api/runs")
async def eval_run(
    data: dict, authorization: str = Depends(team_header), x_admin_key: str = Header("")
):
    admin(x_admin_key)
    team = auth(authorization)
    rid = secrets.token_hex(8)
    if not isinstance(data.get("dataset"), str) or not isinstance(
        data.get("prompt", "refund"), str
    ):
        raise HTTPException(400, "Dataset and prompt required")
    with db() as c:
        ds = c.execute(
            "SELECT items FROM datasets WHERE name=?", (data["dataset"],)
        ).fetchone()
        versions = c.execute(
            "SELECT version,template FROM prompts WHERE name=? AND version IN (1,2) ORDER BY version",
            (data.get("prompt", "refund"),),
        ).fetchall()
        if not ds or len(versions) != 2:
            raise HTTPException(400, "Dataset and versions 1,2 required")
        models = [(n, p[2]) for n, p in runtime.PROVIDERS.items() if p[0]]
        if not models:
            raise HTTPException(503, "No providers")
        plan = dict(
            items=json.loads(ds[0]), versions=list(map(tuple, versions)), models=models
        )
        c.execute("INSERT INTO runs VALUES(?,?,?)", (rid, "running", "[]"))
        c.execute("INSERT INTO jobs VALUES(?,?,?)", (rid, team["id"], json.dumps(plan)))
    return {"run_id": rid}


@router.get("/api/prompts/{name}")
async def list_versions(name: str, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        return {
            "versions": [
                dict(row)
                for row in c.execute(
                    "SELECT version,active,template FROM prompts WHERE name=? ORDER BY version",
                    (name,),
                )
            ]
        }


@router.get("/api/runs/{rid}")
async def get_run(rid: str, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        r = c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return {"status": r["status"], "results": json.loads(r["data"])}
