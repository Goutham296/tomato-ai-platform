import pytest

from app.core import runtime
from tests.helpers import request


def test_chaos(gateway):
    c, h, calls = gateway
    r = request(c, {**h, "X-Tomato-Chaos": "fail-provider=groq"}, stream=True)
    assert r.status_code == 200 and calls[0][0] == "gemini.test"
    assert runtime.breakers["groq"].failures == 0


def test_retry_fallback(gateway):
    c, h, calls = gateway
    r = request(c, h, messages=[{"role": "user", "content": "fail"}], stream=True)
    assert r.status_code == 200
    assert [x[0] for x in calls] == ["groq.test", "groq.test", "gemini.test"]


@pytest.mark.parametrize("pct,expected", [("100", "gemini"), ("0", "groq")])
def test_ab(gateway, monkeypatch, pct, expected):
    c, h, calls = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture")
    monkeypatch.setenv("AB_GEMINI_PERCENT", pct)
    for stream in [True, False]:
        assert request(c, h, model="auto", stream=stream).is_success
    assert [host for host, _ in calls] == [expected + ".test"] * 2
    c.portal.call(runtime.queue.join)
    stats = c.get("/api/metrics", headers={"X-Admin-Key": "fixture"}).json()
    assert stats["experiments"][expected]["requests"] == 2


def test_explicit_model_not_in_experiment(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("AB_GEMINI_PERCENT", "100")
    assert request(c, h, model="groq").is_success
    assert calls[0][0] == "groq.test"
