import app
from test_gateway import gateway, request
from improvements import refund_once


def test_refund_idempotency(gateway):
    c, h, _ = gateway
    team = app.auth(h["Authorization"])["id"]
    assert refund_once(app.db, team, "T100", app.ORDERS["T100"])["simulated"]
    assert refund_once(app.db, team, "T100", app.ORDERS["T100"])["already_refunded"]
    assert not refund_once(app.db, team, "T101", app.ORDERS["T101"])["simulated"]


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
