import app
from fastapi.testclient import TestClient


def test_interrupted_eval_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "restart.db"))
    monkeypatch.setenv("ADMIN_KEY", "test-admin")
    app.init()
    with app.db() as c:
        c.execute("INSERT INTO runs VALUES('old','running','[]')")
    with TestClient(app.app) as c:
        assert (
            c.get("/api/runs/old", headers={"X-Admin-Key": "test-admin"}).json()[
                "status"
            ]
            == "interrupted"
        )
        assert c.get("/api/runs/old").status_code == 401


def test_hooks_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "secure.db"))
    monkeypatch.delenv("ENABLE_EVAL_HOOKS", raising=False)
    with TestClient(app.app) as c:
        assert c.post("/api/eval/team", json={}).status_code == 404
        assert c.get("/api/eval/providers").status_code == 404
