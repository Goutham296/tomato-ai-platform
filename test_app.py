import app
from fastapi.testclient import TestClient


def test_redaction():
    assert (
        app.redact("9876543210 abc@example.com ABCDE1234F 1234 5678 9012")
        == "[PHONE] [EMAIL] [PAN] [AADHAAR]"
    )


def test_vectors():
    assert (
        abs(app.similarity(app.embed("hello world"), app.embed("hello world")) - 1)
        < 1e-9
    )


def test_hooks_and_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("ENABLE_EVAL_HOOKS", "true")
    with TestClient(app.app) as c:
        assert c.get("/health").status_code == 200
        key = c.post("/api/eval/team", json={"rpm": 0}).json()["api_key"]
        body = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}
        assert c.post("/v1/chat/completions", json=body).status_code == 401
        assert (
            c.post(
                "/v1/chat/completions",
                json=body,
                headers={"Authorization": "Bearer " + key},
            ).status_code
            == 429
        )
