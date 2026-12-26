import json
import math
from collections import defaultdict

from fastapi import APIRouter, Header

from app.core import runtime
from app.core.security import admin
from app.database.sqlite import db
from app.services import experiments, shadow

router = APIRouter()


@router.get("/api/metrics")
def metrics(x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        rows = [
            json.loads(r[0])
            for r in c.execute(
                "SELECT data FROM (SELECT ts,id,data FROM traces ORDER BY ts DESC,id DESC LIMIT 10000) ORDER BY ts,id"
            )
        ]
    out = {}
    groups = defaultdict(list)
    for row in rows:
        groups[row["team"]].append(row)
    for team, rr in groups.items():
        ls = sorted(r["latency_ms"] for r in rr)
        n = len(rr)
        out[team] = {
            "requests": n,
            "p50_ms": ls[math.ceil(n * 0.5) - 1],
            "p95_ms": ls[math.ceil(n * 0.95) - 1],
            "error_rate": sum(r["error"] for r in rr) / n,
            "cache_hit_rate": sum(r["cache_hit"] for r in rr) / n,
            "spend_inr": sum(r["inr"] for r in rr),
        }
    return {
        "experiments": experiments.summary(rows),
        "shadow": shadow.summary(),
        "teams": out,
        "dropped_traces": runtime.dropped,
        "recent_traces": rows[-50:],
    }


@router.get("/api/metrics/yesterday")
def yesterday_spend(x_admin_key: str = Header("")):
    """Most recent completed calendar day in IST, over persisted traces."""
    from datetime import datetime, timedelta, timezone

    ist = timezone(timedelta(hours=5, minutes=30))
    end = datetime.now(ist).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=1)
    admin(x_admin_key)
    totals = defaultdict(float)
    with db() as c:
        for row in c.execute("SELECT team,data FROM traces WHERE ts>=? AND ts<?",
                             (start.timestamp(), end.timestamp())):
            totals[row["team"]] += json.loads(row["data"])["inr"]
    leaders = sorted(totals.items(), key=lambda x: (-x[1], x[0]))
    return {"date_ist": start.date().isoformat(), "top_team": leaders[0][0] if leaders else None,
            "estimated_inr": leaders[0][1] if leaders else 0, "teams_with_traces": len(leaders)}
