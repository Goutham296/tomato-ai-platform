import pytest
from fastapi.testclient import TestClient

from app.core import runtime
from tests.helpers import request


def test_bearer(gateway):
    c, h, _ = gateway
    assert request(c, {"Authorization": h["Authorization"][7:]}).status_code == 401


def test_invalid_schema(gateway):
    c, h, calls = gateway
    for schema in [{"type": "wrong"}, {"$ref": "external"}, None]:
        assert (
            request(
                c, h, response_format={"json_schema": {"schema": schema}}
            ).status_code
            == 422
        )
    assert not calls


def test_one_repair(gateway):
    c, h, calls = gateway
    assert (
        request(
            c, h, response_format={"json_schema": {"schema": {"type": "object"}}}
        ).status_code
        == 502
    )
    assert len(calls) == 2


def test_hooks_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB", str(tmp_path / "secure.db"))
    monkeypatch.delenv("ENABLE_EVAL_HOOKS", raising=False)
    with TestClient(runtime.app) as c:
        assert c.post("/api/eval/team", json={}).status_code == 404
        assert c.get("/api/eval/providers").status_code == 404


def test_admin_validation(gateway, monkeypatch):
    c, h, _ = gateway
    monkeypatch.setenv("ADMIN_KEY", "test-admin")
    headers = {"X-Admin-Key": "test-admin"}
    assert (
        c.post("/api/datasets/x", headers=headers, json={"items": [{}]}).status_code
        == 422
    )
    assert (
        c.post(
            "/api/prompts/refund/1", headers=headers, json={"template": "test"}
        ).status_code
        == 409
    )
    assert c.post("/api/refund", headers=h, json={}).status_code == 422


@pytest.mark.parametrize("value", [-1, 0, "bad", 9000, True])
def test_bad_tokens(gateway, value):
    c, h, _ = gateway
    assert request(c, h, max_tokens=value).status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"rpm": "bad"},
        {"rpm": 999999},
        {"budget_inr": 999999},
        {"blocked_topics": "bad"},
    ],
)
def test_bad_team(gateway, body):
    c, _, _ = gateway
    assert c.post("/api/eval/team", json=body).status_code == 422


def test_hooks_and_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("ENABLE_EVAL_HOOKS", "true")
    with TestClient(runtime.app) as c:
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
