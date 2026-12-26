from tests.helpers import request


def test_dashboard(gateway):
    c, _, _ = gateway
    r = c.get("/")
    assert (
        r.status_code == 200
        and "AI control plane" in r.text
        and "Recent traces" in r.text
    )
    assert "innerHTML" not in r.text


def test_host_script(gateway, monkeypatch):
    from scripts.verify_host import verify

    monkeypatch.setenv("ADMIN_KEY", "fixture")
    c, h, calls = gateway
    verify(c, "fixture")
    assert [host for host, _ in calls] == ["groq.test"] * 2 + ["gemini.test"] * 2


def test_accio_contract(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.delenv("AB_GEMINI_PERCENT", raising=False)
    assert c.get("/api/eval/providers").json() == {"providers": ["groq", "gemini"]}
    key = c.post(
        "/api/eval/team",
        json={"rpm": 5, "budget_inr": 10, "blocked_topics": ["gambling"]},
    ).json()["api_key"]
    headers = {"Authorization": "Bearer " + key}
    assert (
        request(
            c, headers, model="auto", messages=[{"role": "user", "content": "gambling"}]
        ).status_code
        == 400
    )
    assert request(c, headers, model="auto").status_code == 200
    assert request(c, headers, model="unrecognized").status_code == 200
    assert (
        request(
            c, {**headers, "X-Tomato-Chaos": "fail-provider=groq"}, model="auto"
        ).status_code
        == 200
    )
    assert [host for host, _ in calls] == ["groq.test", "groq.test", "gemini.test"]
    assert request(c, headers, model="auto").status_code == 200
    assert request(c, headers, model="auto").status_code == 429


def test_dashboard_assets(gateway):
    client, _, _ = gateway
    page = client.get("/").text
    for path, mime in [
        ("/static/styles.css", "text/css"),
        ("/static/dashboard.js", "javascript"),
    ]:
        assert path in page
        response = client.get(path)
        assert response.status_code == 200 and response.content
        assert mime in response.headers["content-type"]
        assert "innerHTML" not in response.text


def test_initial_status_without_browser_fetch(gateway, monkeypatch):
    from app.core import runtime

    client, _, calls = gateway
    for count in (2, 1, 0):
        providers = dict(list(runtime.PROVIDERS.items())[:count])
        monkeypatch.setattr(runtime, "PROVIDERS", providers)
        response = client.get("/")
        assert f"Gateway ok · {count} configured provider" in response.text
        assert "{{gateway_status}}" not in response.text
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/health").json()["configured_providers"] == count
    assert not calls


def test_swagger_team_authorization(gateway):
    client, _, _ = gateway
    schema = client.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["TeamKey"]["scheme"] == "bearer"
    for path in ("/v1/chat/completions", "/api/refund", "/api/runs"):
        operation = schema["paths"][path]["post"]
        assert {"TeamKey": []} in operation["security"]
        assert all(
            entry["name"].lower() != "authorization"
            for entry in operation.get("parameters", [])
        )
