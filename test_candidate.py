import app, experiments, pytest
from test_gateway import gateway, request


@pytest.mark.parametrize("pct,expected", [("100", "gemini"), ("0", "groq")])
def test_ab(gateway, monkeypatch, pct, expected):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture")
    monkeypatch.setenv("AB_GEMINI_PERCENT", pct)
    for stream in [True, False]:
        assert request(c, h, model="auto", stream=stream).is_success
    assert [host for host, _ in calls] == [expected + ".test"] * 2
    c.portal.call(app.queue.join)
    stats = c.get("/api/metrics", headers={"X-Admin-Key": "fixture"}).json()
    assert stats["experiments"][expected]["requests"] == 2


def test_explicit_model_not_in_experiment(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("AB_GEMINI_PERCENT", "100")
    assert request(c, h, model="groq").is_success
    assert calls[0][0] == "groq.test"


def test_stable_assignment(monkeypatch):
    monkeypatch.setenv("AB_GEMINI_PERCENT", "50")
    arms = [experiments.assign("team", {}, ["gemini", "groq"], None) for _ in range(20)]
    assert len(set(arms)) == 1


def test_hindi():
    assert (
        app.redact("आधार १२३४ ५६७८ ९०१२ और फोन +९१ ९८७६५४३२१०")
        == "आधार [AADHAAR] और फोन [PHONE]"
    )


def test_host_script(gateway, monkeypatch):
    from verify_host import verify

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
