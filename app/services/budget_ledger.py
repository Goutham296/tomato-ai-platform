"""SQLite transactional admission control shared by processes on one host."""

import os
import secrets
import time

from fastapi import HTTPException


def initialize(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS admissions(id TEXT PRIMARY KEY, team TEXT, ts REAL);
    CREATE INDEX IF NOT EXISTS admissions_ts ON admissions(ts);
    CREATE TABLE IF NOT EXISTS holds(id TEXT PRIMARY KEY, team TEXT, cost REAL, tokens INTEGER);
    CREATE INDEX IF NOT EXISTS holds_team ON holds(team);""")


def admit(db, team):
    with db() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        now = time.time()
        c.execute("DELETE FROM admissions WHERE ts<=?", (now - 60,))
        if (
            c.execute(
                "SELECT count(*) FROM admissions WHERE team=?", (team["id"],)
            ).fetchone()[0]
            >= c.execute("SELECT rpm FROM teams WHERE id=?", (team["id"],)).fetchone()[0]
        ):
            raise HTTPException(
                429, "Rate limit exceeded", headers={"Retry-After": "60"}
            )
        c.execute(
            "INSERT INTO admissions VALUES(?,?,?)",
            (secrets.token_hex(16), team["id"], now),
        )


def reserve(db, team, cost, tokens):
    rid = secrets.token_hex(16)
    with db() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        current = c.execute(
            "SELECT spent,tokens,budget,token_budget FROM teams WHERE id=?",
            (team["id"],),
        ).fetchone()
        held = c.execute(
            "SELECT coalesce(sum(cost),0),coalesce(sum(tokens),0) FROM holds WHERE team=?",
            (team["id"],),
        ).fetchone()
        total = (
            c.execute("SELECT coalesce(sum(spent),0) FROM teams").fetchone()[0]
            + c.execute("SELECT coalesce(sum(cost),0) FROM holds").fetchone()[0]
        )
        cap = float(os.getenv("GLOBAL_BUDGET_INR", "500"))
        if (
            current[0] + held[0] + cost > current[2]
            or current[1] + held[1] + tokens > current[3]
            or total + cost > cap
        ):
            raise HTTPException(429, "Budget exceeded")
        c.execute("INSERT INTO holds VALUES(?,?,?,?)", (rid, team["id"], cost, tokens))
    return rid


def admit_and_reserve(db, team, cost, tokens):
    admit(db, team)
    try:
        return reserve(db, team, cost, tokens)
    except HTTPException as exc:
        # The batch commits the admission, even when reserving fails.
        return exc


def settle(db, rid, cost, tokens):
    with db() as c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT team FROM holds WHERE id=?", (rid,)).fetchone()
        if row:
            c.execute(
                "UPDATE teams SET spent=spent+?,tokens=tokens+? WHERE id=?",
                (cost, tokens, row[0]),
            )
            c.execute("DELETE FROM holds WHERE id=?", (rid,))


def reconcile_interrupted(c):
    """Charge outstanding reservations conservatively at exclusive startup.

    Actual upstream usage is unknown after a crash; never silently release it.
    Must not run while another gateway worker is active.
    """
    c.execute("BEGIN IMMEDIATE")
    c.execute("""UPDATE teams SET spent=spent+coalesce((SELECT sum(cost) FROM holds WHERE team=teams.id),0),
        tokens=tokens+coalesce((SELECT sum(tokens) FROM holds WHERE team=teams.id),0)
        WHERE id IN (SELECT team FROM holds)""")
    c.execute("DELETE FROM holds")


class BatchWriter:
    """Group concurrent admissions, reservations and settlements into one commit."""

    def __init__(self, db):
        self.db = db
        self.pending = []
        self.task = None

    async def submit(self, operation, *args):
        import asyncio

        future = asyncio.get_running_loop().create_future()
        self.pending.append((operation, args, future))
        if self.task is None:
            self.task = asyncio.create_task(self.drain())
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            if operation in (reserve, admit_and_reserve):
                rid = await future
                await self.submit(settle, rid, 0, 0)
            raise

    async def drain(self):
        import asyncio

        try:
            while self.pending:
                batch, self.pending = self.pending, []
                try:
                    results = await asyncio.to_thread(self.commit, batch)
                except Exception as exc:
                    results = [exc] * len(batch)
                for (_, _, future), result in zip(batch, results):
                    if not future.done():
                        if isinstance(result, Exception):
                            future.set_exception(result)
                        else:
                            future.set_result(result)
        finally:
            self.task = None

    def commit(self, batch):
        from contextlib import nullcontext

        results = []
        with self.db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for operation, args, _ in batch:
                connection.execute("SAVEPOINT item")
                try:
                    results.append(operation(lambda: nullcontext(connection), *args))
                except Exception as exc:
                    connection.execute("ROLLBACK TO item")
                    results.append(exc)
                connection.execute("RELEASE item")
        return results
