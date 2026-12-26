import json
import time

from fastapi.testclient import TestClient

from app.core import runtime
from app.core.security import auth
from app.database.sqlite import db as connect_db
from app.database.sqlite import init
from tests.helpers import request


def test_missing_dataset(gateway, monkeypatch):
    c, h, _ = gateway
    monkeypatch.setenv("ADMIN_KEY", "test-admin")
    assert (
        c.post(
            "/api/runs", json={}, headers={**h, "X-Admin-Key": "test-admin"}
        ).status_code
        == 400
    )


def test_control(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "test")
    a = {**h, "X-Admin-Key": "test"}
    assert c.get("/api/prompts/refund").status_code == 401
    for n in [2, 1]:
        assert c.post(f"/api/prompts/refund/{n}/promote", headers=a).is_success
        assert [
            i["version"]
            for i in c.get("/api/prompts/refund", headers=a).json()["versions"]
            if i["active"]
        ] == [n]
    assert c.post(
        "/api/datasets/demo",
        headers=a,
        json={"items": [{"question": "hi", "expected": "hello"}]},
    ).is_success
    rid = c.post("/api/runs", headers=a, json={"dataset": "demo"}).json()["run_id"]
    for _ in range(100):
        result = c.get("/api/runs/" + rid, headers=a).json()
        if result["status"] != "running":
            break
        time.sleep(0.03)
    assert result["status"] == "complete" and len(result["results"]) == 4


def test_resume(gateway):
    c, h, calls = gateway
    plan = dict(
        items=[dict(question="hi", expected="hello")],
        versions=[[1, "{question}"], [2, "{question}"]],
        models=[["groq", "g"]],
    )
    with connect_db() as db:
        db.execute("INSERT INTO runs VALUES('resume','running','[{}]')")
        db.execute(
            "INSERT INTO jobs VALUES('resume',?,?)",
            (auth(h["Authorization"])["id"], json.dumps(plan)),
        )
    for _ in range(100):
        with connect_db() as db:
            state = db.execute("SELECT status FROM runs WHERE id='resume'").fetchone()[
                0
            ]
        if state != "running":
            break
        time.sleep(0.03)
    assert state == "complete" and len(calls) == 1


def test_interrupted_eval_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB", str(tmp_path / "restart.db"))
    monkeypatch.setenv("ADMIN_KEY", "test-admin")
    init()
    with connect_db() as c:
        c.execute("INSERT INTO runs VALUES('old','running','[]')")
    with TestClient(runtime.app) as c:
        assert (
            c.get("/api/runs/old", headers={"X-Admin-Key": "test-admin"}).json()[
                "status"
            ]
            == "interrupted"
        )
        assert c.get("/api/runs/old").status_code == 401


def test_eval_no_fallback(gateway):
    c, h, calls = gateway
    r = request(
        c,
        h,
        tomato_eval_provider="groq",
        messages=[{"role": "user", "content": "fail"}],
    )
    assert r.status_code == 503
    assert all(host == "groq.test" for host, _ in calls)


def test_eval_no_cache(gateway):
    c, h, calls = gateway
    for _ in range(2):
        assert (
            request(c, h, tomato_eval_provider="groq", temperature=0).status_code == 200
        )
    assert len(calls) == 2
