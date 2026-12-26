import json

from app.database.sqlite import db


def test_recent_window_excludes_oldest_trace(gateway, monkeypatch):
    client, _, _ = gateway
    monkeypatch.setenv("ADMIN_KEY", "fixture")
    with db() as connection:
        connection.executemany(
            "INSERT INTO traces(id,team,ts,data) VALUES (?, 'demo', ?, ?)",
            (
                (
                    str(i),
                    i,
                    json.dumps(
                        dict(
                            team="demo",
                            latency_ms=i,
                            error=False,
                            cache_hit=False,
                            inr=1,
                        )
                    ),
                )
                for i in range(10001)
            ),
        )
    metrics = client.get("/api/metrics", headers={"X-Admin-Key": "fixture"}).json()
    team = metrics["teams"]["demo"]
    assert team["requests"] == 10000 and team["p95_ms"] == 9500
    assert [r["latency_ms"] for r in metrics["recent_traces"]] == list(
        range(9951, 10001)
    )
