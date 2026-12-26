from app.core import runtime
from app.services import semantic_cache as semantic
from tests.helpers import request


def test_domain_cache(gateway):
    c, h, calls = gateway
    for text in [
        "Explain shipping fees",
        "Describe delivery costs",
        "Explain delivery times",
        "Explain delivery costs in Hyderabad",
        "Explain shipping fees",
    ]:
        assert (
            request(
                c,
                h,
                temperature=0,
                messages=[dict(role="user", content="Public FAQ: " + text)],
            ).status_code
            == 200
        )
    assert len(calls) == 3


def test_expiry(gateway):
    c, h, calls = gateway
    k = c.post("/api/eval/team", json={"ttl": 0}).json()["api_key"]
    for _ in range(2):
        request(
            c,
            {"Authorization": "Bearer " + k},
            temperature=0,
            messages=[dict(role="user", content="Public FAQ: delivery")],
        )
    assert len(calls) == 2


def test_semantic_mock(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("SEMANTIC_MODEL", "mock")
    monkeypatch.setattr(semantic, "vector", lambda text: [1.0, 0.0])
    runtime.semantic_cache.clear()

    def ask(headers, text):
        return request(
            c, headers, temperature=0, messages=[{"role": "user", "content": text}]
        )

    assert ask(h, "Public FAQ: Explain delivery").status_code == 200
    assert ask(h, "Public FAQ: Describe shipping").status_code == 200
    assert len(calls) == 1
    key = c.post("/api/eval/team", json={}).json()["api_key"]
    assert (
        ask(
            {"Authorization": "Bearer " + key}, "Public FAQ: Describe shipping"
        ).status_code
        == 200
    )
    assert len(calls) == 2
    assert ask(h, "Public FAQ: Where is my order").status_code == 200
    assert len(calls) == 3


def test_reverse_route_is_a_cache_miss(gateway):
    client, headers, calls = gateway
    for route in ("Delhi to Hyderabad", "Hyderabad to Delhi"):
        response = request(
            client, headers, temperature=0,
            messages=[{"role": "user", "content": "Public FAQ: shipping fees from " + route}],
        )
        assert response.status_code == 200
    assert len(calls) == 2


