import asyncio
import json
import logging
import sqlite3
import time

from app.core import runtime
from app.database.sqlite import db
from app.services.gateway_client import gateway_call


def pending():
    with db() as c:
        return c.execute(
            "SELECT jobs.id,team,plan,data FROM jobs JOIN runs USING(id) WHERE status='running' ORDER BY jobs.rowid LIMIT 1"
        ).fetchone()


def checkpoint(rid, results, status):
    with db() as c:
        c.execute(
            "UPDATE runs SET data=?,status=? WHERE id=?",
            (json.dumps(results), status, rid),
        )
        if status != "running":
            c.execute("DELETE FROM jobs WHERE id=?", (rid,))


async def execute_job(row):
    rid, team, plan, data = row
    plan = json.loads(plan)
    results = json.loads(data)
    token = runtime.worker_team.set(team)
    try:
        index = 0
        for version, template in plan["versions"]:
            for name, model in plan["models"]:
                provider = runtime.PROVIDERS[name]
                if model != provider[2]:
                    raise ValueError("Provider changed")
                for item in plan["items"]:
                    index += 1
                    if index <= len(results):
                        continue
                    start = time.monotonic()
                    body = {
                        "model": model,
                        "messages": [
                            {
                                "role": "user",
                                "content": template.replace(
                                    "{question}", item["question"]
                                ),
                            }
                        ],
                        "temperature": 0,
                        "tomato_eval_provider": name,
                    }
                    response = await gateway_call("internal-eval", body)
                    answer = response["choices"][0]["message"]["content"]
                    u = response.get("usage") or {}
                    results.append(
                        dict(
                            version=version,
                            requested_provider=name,
                            actual_model=response.get("model"),
                            correct=item["expected"].casefold() in answer.casefold(),
                            latency_ms=(time.monotonic() - start) * 1000,
                            estimated_inr=(
                                u.get("prompt_tokens", 0) * provider[3]
                                + u.get("completion_tokens", 0) * provider[4]
                            )
                            / 1000
                            if u
                            else None,
                        )
                    )
                    checkpoint(rid, results, "running")
        checkpoint(rid, results, "complete")
    except Exception:
        checkpoint(rid, results, "failed")
    finally:
        runtime.worker_team.reset(token)


async def eval_worker():
    while True:
        try:
            row = await asyncio.to_thread(pending)
            if row:
                await execute_job(row)
                continue
        except sqlite3.Error:
            logging.warning("Evaluation store unavailable")
        await asyncio.sleep(0.25)
