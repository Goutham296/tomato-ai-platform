import concurrent.futures
import pytest
from fastapi import HTTPException
import app, ledger, semantic
from test_gateway import gateway, request


def test_atomic_budget(gateway):
    c, h, _ = gateway
    team = app.auth(h["Authorization"])

    def attempt(_):
        try:
            return ledger.reserve(app.db, team, 30, 100)
        except HTTPException:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(attempt, range(12)))
    assert sum(x is not None for x in ids) == 3
    for rid in filter(None, ids):
        ledger.settle(app.db, rid, 1, 2)
    with app.db() as db:
        assert db.execute("select spent from teams").fetchone()[0] == 3
        assert db.execute("select count(*) from holds").fetchone()[0] == 0


def test_global_cap(gateway, monkeypatch):
    c, h, _ = gateway
    monkeypatch.setenv("GLOBAL_BUDGET_INR", "0.001")
    assert request(c, h).status_code == 429


def test_shared_rpm(gateway):
    c, _, _ = gateway
    key = c.post("/api/eval/team", json={"rpm": 3}).json()["api_key"]
    team = app.auth("Bearer " + key)

    def attempt(_):
        try:
            ledger.admit(app.db, team)
            return True
        except HTTPException:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(attempt, range(10))) == 3


def test_semantic_mock(gateway, monkeypatch):
    c, h, calls = gateway
    monkeypatch.setenv("SEMANTIC_MODEL", "mock")
    monkeypatch.setattr(semantic, "vector", lambda text: [1.0, 0.0])
    app.semantic_cache.clear()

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


def test_fifty_mock_streams(gateway):
    import time, json

    c, h, _ = gateway

    def run(_):
        start = time.perf_counter()
        r = request(c, h, stream=True, max_tokens=8)
        return r.status_code, "[DONE]" in r.text, (time.perf_counter() - start) * 1000

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
        results = list(pool.map(run, range(50)))
    assert all(status == 200 and done for status, done, _ in results)
    times = sorted(t for _, _, t in results)
    print(
        "50 mock stream requests: p50=%.2fms p95=%.2fms (end-to-end, not gateway overhead)"
        % (times[24], times[47])
    )
