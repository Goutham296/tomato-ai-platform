import asyncio
import concurrent.futures

import httpx
from fastapi import HTTPException

from app.core import runtime
from app.core.security import auth, create_team
from app.database.sqlite import db as connect_db
from app.database.sqlite import init
from app.services import budget_ledger as ledger
from tests.helpers import request


def test_restart_charges_holds_once(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB", str(tmp_path / "restart.db"))
    init()
    team = create_team({})
    with connect_db() as c:
        t = dict(
            c.execute("SELECT * FROM teams WHERE id=?", (team["team_id"],)).fetchone()
        )
    ledger.reserve(connect_db, t, 2.5, 100)
    init()
    init()
    with connect_db() as c:
        row = c.execute(
            "SELECT spent,tokens FROM teams WHERE id=?", (t["id"],)
        ).fetchone()
        assert tuple(row) == (2.5, 100)
        assert c.execute("SELECT count(*) FROM holds").fetchone()[0] == 0


def test_batch_isolation(gateway):

    c, h, _ = gateway
    team = auth(h["Authorization"])

    async def run():
        submit = runtime.app.state.ledger.submit
        ids = await asyncio.gather(
            *(submit(ledger.reserve, team, 40, 10) for _ in range(5)),
            return_exceptions=True,
        )
        assert sum(isinstance(i, str) for i in ids) == 2
        assert all(i.status_code == 429 for i in ids if not isinstance(i, str))

    c.portal.call(run)


def test_atomic_budget(gateway):
    c, h, _ = gateway
    team = auth(h["Authorization"])

    def attempt(_):
        try:
            return ledger.reserve(connect_db, team, 30, 100)
        except HTTPException:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(attempt, range(12)))
    assert sum(x is not None for x in ids) == 3
    for rid in filter(None, ids):
        ledger.settle(connect_db, rid, 1, 2)
    with connect_db() as db:
        assert db.execute("select spent from teams").fetchone()[0] == 3
        assert db.execute("select count(*) from holds").fetchone()[0] == 0


def test_global_cap(gateway, monkeypatch):
    c, h, _ = gateway
    monkeypatch.setenv("GLOBAL_BUDGET_INR", "0.001")
    assert request(c, h).status_code == 429


def test_shared_rpm(gateway):
    c, _, _ = gateway
    key = c.post("/api/eval/team", json={"rpm": 3}).json()["api_key"]
    team = auth("Bearer " + key)

    def attempt(_):
        try:
            ledger.admit(connect_db, team)
            return True
        except HTTPException:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(attempt, range(10))) == 3


def test_missing_usage(gateway):
    c, h, _ = gateway
    old = runtime.app.state.client
    runtime.app.state.client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"choices": [{"message": {"content": "hello"}}]}
            )
        )
    )
    c.portal.call(old.aclose)
    assert request(c, h).status_code == 200
    with connect_db() as db:
        assert db.execute("select spent from teams").fetchone()[0] > 0


def test_team_cap(gateway, monkeypatch):
    c, _, _ = gateway
    monkeypatch.setenv("MAX_DEMO_TEAMS", "1")
    assert c.post("/api/eval/team", json={}).status_code == 429


def test_zero_budget_blocks_before_provider(gateway):
    client, _, calls = gateway
    key = client.post("/api/eval/team", json={"budget_inr": 0}).json()["api_key"]
    assert request(client, {"Authorization": "Bearer " + key}).status_code == 429
    assert not calls
