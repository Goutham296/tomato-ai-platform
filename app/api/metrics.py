import json
import math
from collections import defaultdict

from fastapi import APIRouter, Header

from app.core import runtime
from app.core.security import admin
from app.database.sqlite import db
from app.services import experiments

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
        "teams": out,
        "dropped_traces": runtime.dropped,
        "recent_traces": rows[-50:],
    }
