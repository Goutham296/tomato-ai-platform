from test_gateway import gateway, request


def test_dashboard(gateway):
    c, _, _ = gateway
    r = c.get("/")
    assert (
        r.status_code == 200
        and "AI control plane" in r.text
        and "Recent traces" in r.text
    )
    assert "innerHTML" not in r.text


def test_missing_dataset(gateway, monkeypatch):
    c, h, _ = gateway
    monkeypatch.setenv("ADMIN_KEY", "test-admin")
    assert (
        c.post(
            "/api/runs", json={}, headers={**h, "X-Admin-Key": "test-admin"}
        ).status_code
        == 400
    )
