from app.providers.routing import Circuit
from app.services import experiments


def test_circuit():
    now = [0]
    b = Circuit(threshold=2, cooldown=5, clock=lambda: now[0])
    assert b.acquire()
    b.failure()
    assert b.acquire()
    b.failure()
    assert not b.acquire()
    now[0] = 6
    assert b.acquire()
    assert not b.acquire()
    b.success()
    assert b.acquire()


def test_stable_assignment(monkeypatch):
    monkeypatch.setenv("AB_GEMINI_PERCENT", "50")
    arms = [experiments.assign("team", {}, ["gemini", "groq"], None) for _ in range(20)]
    assert len(set(arms)) == 1
