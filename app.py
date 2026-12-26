import experiments
import asyncio, os, time, json, re, hashlib, secrets, sqlite3, math
from collections import defaultdict, Counter
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import StreamingResponse, HTMLResponse
from jsonschema import validate, ValidationError
from routing import Circuit, retryable, chunks
from hardening import number, validate_chat, usage
from improvements import refund_once
import ledger
import semantic
import logging
from jsonschema import SchemaError

DB = os.getenv("DB_PATH", "tomato.db")
PROVIDERS = {
    "groq": (
        os.getenv("GROQ_API_KEY"),
        "https://api.groq.com/openai/v1",
        os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
        0.059,
        0.079,
    ),
    "gemini": (
        os.getenv("GEMINI_API_KEY"),
        "https://generativelanguage.googleapis.com/v1beta/openai",
        os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        0.025,
        0.21,
    ),
}
# Illustrative INR per 1K tokens; configure against actual provider tariffs.
for name, p in list(PROVIDERS.items()):
    PROVIDERS[name] = (
        *p[:3],
        float(os.getenv(name.upper() + "_INPUT_INR", p[3])),
        float(os.getenv(name.upper() + "_OUTPUT_INR", p[4])),
    )
queue = asyncio.Queue(maxsize=10000)
lock = asyncio.Lock()
rates = defaultdict(list)
breakers = defaultdict(Circuit)
cache = defaultdict(list)
semantic_cache = defaultdict(list)
latency = defaultdict(lambda: 1.0)
reservations = defaultdict(lambda: [0, 0])
dropped = 0


def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init():
    with db() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY, keyhash TEXT UNIQUE,rpm INTEGER,budget REAL,token_budget INTEGER,spent REAL DEFAULT 0,tokens INTEGER DEFAULT 0,policy TEXT,topics TEXT,threshold REAL,ttl INTEGER);
 CREATE TABLE IF NOT EXISTS refunds(team TEXT,order_id TEXT,PRIMARY KEY(team,order_id));
 CREATE TABLE IF NOT EXISTS traces(id TEXT PRIMARY KEY,team TEXT,ts REAL,data TEXT);
 CREATE TABLE IF NOT EXISTS prompts(name TEXT,version INTEGER,template TEXT,active INTEGER,PRIMARY KEY(name,version));
 CREATE TABLE IF NOT EXISTS datasets(name TEXT PRIMARY KEY,items TEXT);
 CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,status TEXT,data TEXT);""")
        c.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,team TEXT,plan TEXT)"
        )
        c.execute("PRAGMA journal_mode=WAL")
        ledger.initialize(c)
        ledger.reconcile_interrupted(c)
        # Single-worker deployment: interrupted runs must not remain running forever.
        c.execute(
            "UPDATE runs SET status='interrupted' WHERE status='running' AND id NOT IN (SELECT id FROM jobs)"
        )
        c.execute(
            "INSERT OR IGNORE INTO prompts VALUES('refund',1,'Resolve refunds using order tools. Never invent orders. {question}',1)"
        )
        c.execute(
            "INSERT OR IGNORE INTO prompts VALUES('refund',2,'Check the order first. Refund only eligible paid orders. Explain the result. {question}',0)"
        )


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def create_team(data):
    key = "tm_" + secrets.token_urlsafe(24)
    tid = secrets.token_hex(8)
    policy = data.get("policy", "cheapest")
    threshold = number(data, "threshold", 0.96, 1)
    ttl = number(data, "ttl", 300, 86400, True)
    rpm = number(data, "rpm", 60, 120, True)
    budget = number(data, "budget_inr", 100, 500)
    tokens = number(data, "token_budget", 1000000, 2000000, True)
    topics = data.get("blocked_topics", [])
    if (
        not isinstance(topics, list)
        or len(topics) > 50
        or any(not isinstance(t, str) or len(t) > 200 for t in topics)
    ):
        raise HTTPException(422, "Invalid blocked_topics")
    if (
        policy not in ("cheapest", "fastest", "best quality")
        or not 0 <= threshold <= 1
        or ttl < 0
    ):
        raise HTTPException(400, "Invalid policy/cache settings")
    with db() as c:
        c.execute(
            "INSERT INTO teams VALUES(?,?,?,?,?,0,0,?,?,?,?)",
            (
                tid,
                digest(key),
                rpm,
                budget,
                tokens,
                policy,
                json.dumps(data.get("blocked_topics", [])),
                threshold,
                ttl,
            ),
        )
    return {"api_key": key, "team_id": tid}


from stream_guard import redact, Guard


def clean(v):
    if isinstance(v, str):
        return redact(v)
    if isinstance(v, list):
        return [clean(x) for x in v]
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    return v


def embed(s):
    # Local hashed lexical embeddings; conservative cache also requires exact normalized text.
    v = Counter(re.findall(r"\w+", s.lower()))
    return {digest(k): n for k, n in v.items()}


def similarity(a, b):
    return sum(v * b.get(k, 0) for k, v in a.items()) / (
        math.sqrt(sum(x * x for x in a.values()) * sum(x * x for x in b.values())) or 1
    )


from contextvars import ContextVar

worker_team = ContextVar("worker_team", default=None)


def auth(header):
    if worker_team.get() and header == "Bearer internal-eval":
        with db() as c:
            row = c.execute(
                "SELECT * FROM teams WHERE id=?", (worker_team.get(),)
            ).fetchone()
        if not row:
            raise HTTPException(401, "Unknown evaluation team")
        return dict(row)
    if not header or not header.startswith("Bearer "):
        raise HTTPException(401, "Invalid API key")
    with db() as c:
        r = c.execute(
            "SELECT * FROM teams WHERE keyhash=?",
            (digest((header or "").removeprefix("Bearer ")),),
        ).fetchone()
    if not r:
        raise HTTPException(401, "Invalid API key")
    return dict(r)


def admin(header):
    if not os.getenv("ADMIN_KEY") or not secrets.compare_digest(
        header or "", os.environ["ADMIN_KEY"]
    ):
        raise HTTPException(401, "Admin key required")


def hook():
    if os.getenv("ENABLE_EVAL_HOOKS", "false").lower() != "true":
        raise HTTPException(404)


async def writer():
    global dropped
    while True:
        batch = [await queue.get()]
        await asyncio.sleep(0.01)
        while len(batch) < 200 and not queue.empty():
            batch.append(queue.get_nowait())
        try:
            await asyncio.to_thread(save_traces, batch)
        except Exception:
            logging.exception("Trace persistence failed")
            dropped += len(batch)
        finally:
            for _ in batch:
                queue.task_done()


def save_traces(batch):
    with db() as c:
        c.executemany(
            "INSERT INTO traces VALUES(?,?,?,?)",
            [(t["id"], t["team"], time.time(), json.dumps(t)) for t in batch],
        )


@asynccontextmanager
async def lifespan(app):
    global queue, lock
    queue = asyncio.Queue(maxsize=10000)
    lock = asyncio.Lock()
    init()
    app.state.ledger = ledger.BatchWriter(db)
    app.state.client = httpx.AsyncClient(timeout=25)
    task = asyncio.create_task(writer())
    worker = asyncio.create_task(eval_worker())
    try:
        yield
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        if app.state.ledger.task:
            await app.state.ledger.task
        try:
            await asyncio.wait_for(queue.join(), 5)
        except asyncio.TimeoutError:
            logging.error("Trace shutdown timed out")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await app.state.client.aclose()


app = FastAPI(title="Tomato AI Platform", lifespan=lifespan)


@app.post("/api/eval/team")
async def eval_team(data: dict):
    hook()
    async with lock:
        with db() as c:
            if c.execute("SELECT count(*) FROM teams").fetchone()[0] >= int(
                os.getenv("MAX_DEMO_TEAMS", "100")
            ):
                raise HTTPException(429, "Demo team capacity reached")
        return create_team(data)


@app.get("/api/eval/providers")
async def providers():
    hook()
    return {"providers": [n for n, p in PROVIDERS.items() if p[0]]}


@app.post("/api/teams")
async def teams(data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    return create_team(data)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "configured_providers": sum(bool(p[0]) for p in PROVIDERS.values()),
    }


def order_providers(policy, model):
    names = [n for n, p in PROVIDERS.items() if p[0]]
    if policy == "fastest":
        names.sort(key=lambda n: latency[n])
    elif policy == "best quality":
        names.sort(key=lambda n: -float(os.getenv(n.upper() + "_QUALITY_SCORE", "0")))
    else:
        names.sort(key=lambda n: sum(PROVIDERS[n][3:]))
    names.sort(key=lambda n: PROVIDERS[n][2] != model and n != model)
    return names


async def upstream(body, n, chaos):
    if chaos == n:
        raise RuntimeError("chaos")
    p = PROVIDERS[n]
    payload = {**body, "model": p[2], "stream": False}
    payload.pop("stream_options", None)
    r = await app.state.client.post(
        p[1] + "/chat/completions",
        headers={"Authorization": "Bearer " + p[0]},
        json=payload,
    )
    r.raise_for_status()
    return r.json()


@app.post("/v1/chat/completions")
async def chat(
    body: dict, authorization: str = Header(""), x_tomato_chaos: str = Header("")
):
    global dropped
    validate_chat(body)
    fmt = body.get("response_format", {})
    if "json_schema" in fmt or fmt.get("type") == "json_schema":
        from jsonschema import Draft202012Validator

        spec = fmt.get("json_schema")
        if not isinstance(spec, dict) or not isinstance(spec.get("schema"), dict):
            raise HTTPException(422, "Invalid schema")

        def local_only(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("$ref", "$dynamicRef", "$recursiveRef", "$schema", "$id"):
                        raise HTTPException(422, "Inline schemas only")
                    local_only(v)
            if isinstance(node, list):
                for v in node:
                    local_only(v)

        local_only(spec["schema"])
        try:
            Draft202012Validator.check_schema(spec["schema"])
        except SchemaError:
            raise HTTPException(422, "Invalid schema")
    if body.get("stream") and not body.get("response_format"):
        return await native_chat(body, authorization, x_tomato_chaos)
    team = auth(authorization)
    tid = team["id"]
    start = time.monotonic()
    trace = {
        "id": secrets.token_hex(12),
        "team": tid,
        "route": team["policy"],
        "provider": None,
        "tokens": 0,
        "inr": 0,
        "cache_hit": False,
        "fallback": False,
        "error": False,
    }
    reserved = False
    estimate = 0
    est_tokens = 0
    repaired = False
    try:
        await app.state.ledger.submit(ledger.admit, team)
        if not isinstance(body.get("messages"), list) or not body["messages"]:
            raise HTTPException(400, "messages required")
        raw = json.dumps(body["messages"], ensure_ascii=False).lower()
        if any(str(t).lower() in raw for t in json.loads(team["topics"]) if t):
            raise HTTPException(400, "Blocked topic")
        body = clean(body)
        eval_provider = body.pop("tomato_eval_provider", None)
        names = order_providers(team["policy"], body.get("model", "auto"))
        trace["assigned"] = experiments.assign(tid, body, names, eval_provider)
        if eval_provider is not None:
            if eval_provider not in names:
                raise HTTPException(422, "Invalid evaluation provider")
            names = [eval_provider]
        chaos = (
            x_tomato_chaos.removeprefix("fail-provider=")
            if os.getenv("ENABLE_EVAL_HOOKS", "").lower() == "true"
            else ""
        )
        if not names:
            raise HTTPException(503, "No configured providers")
        # Avoid caching tools, structured outputs, PII-bearing inputs and stochastic requests.
        eligible = (
            not body.get("tools")
            and not body.get("response_format")
            and "[PHONE]" not in str(body)
            and "[EMAIL]" not in str(body)
            and "[PAN]" not in str(body)
            and "[AADHAAR]" not in str(body)
            and body.get("temperature") == 0
            and not chaos
            and not trace["assigned"]
            and eval_provider is None
        )
        key = json.dumps(
            {k: v for k, v in body.items() if k not in ("stream", "stream_options")},
            sort_keys=True,
        )
        vector = embed(key)
        result = None
        if eligible:
            for expiry, k, v, r in cache[tid]:
                if (
                    expiry > time.monotonic()
                    and k == key
                    and similarity(vector, v) >= team["threshold"]
                ):
                    result = json.loads(r)
                    trace["cache_hit"] = True
                    break
        sig = semantic.signature(body) if eligible else None
        sv = None
        if sig and result is None:
            sig = (
                sig[0]
                + json.dumps(
                    [names[0], PROVIDERS[names[0]][2], os.getenv("SEMANTIC_MODEL")]
                ),
                sig[1],
            )
            try:
                sv = await asyncio.to_thread(semantic.vector, sig[1])
                for expiry, context, v, r in semantic_cache[tid]:
                    if (
                        expiry > time.monotonic()
                        and context == sig[0]
                        and semantic.score(sv, v) >= max(0.96, team["threshold"])
                    ):
                        result = json.loads(r)
                        trace["cache_hit"] = True
                        break
            except Exception:
                logging.warning("Semantic model unavailable; exact cache only")
        if result is None:
            est_tokens = len(key) + int(
                body.get("max_tokens", body.get("max_completion_tokens", 1024))
            )
            estimate = est_tokens * max(max(PROVIDERS[n][3:]) for n in names) / 1000 * 2
            reserved = await app.state.ledger.submit(
                ledger.reserve, team, estimate, est_tokens * 2
            )
            if "max_completion_tokens" not in body:
                body.setdefault("max_tokens", 1024)
            for i, n in enumerate(names):
                if chaos == n or not breakers[n].acquire():
                    continue
                for attempt in range(2):
                    try:
                        t = time.monotonic()
                        result = await upstream(body, n, chaos)
                        latency[n] = 0.8 * latency[n] + 0.2 * (time.monotonic() - t)
                        breakers[n].success()
                        trace["provider"] = n
                        trace["fallback"] = i > 0

                        def account(r):
                            a, b = usage(r.get("usage"), est_tokens)
                            trace["tokens"] += a + b
                            trace["inr"] += (
                                a * PROVIDERS[n][3] + b * PROVIDERS[n][4]
                            ) / 1000

                        account(result)
                        schema = (
                            body.get("response_format", {})
                            .get("json_schema", {})
                            .get("schema")
                        )
                        if schema is not None:
                            try:
                                validate(
                                    json.loads(
                                        clean(result)["choices"][0]["message"][
                                            "content"
                                        ]
                                    ),
                                    schema,
                                )
                            except (ValidationError, ValueError, TypeError):
                                if repaired:
                                    raise HTTPException(502, "Schema repair exhausted")
                                repaired = True
                                repair = {
                                    **body,
                                    "messages": body["messages"]
                                    + [
                                        {
                                            "role": "user",
                                            "content": "Return valid JSON matching the requested schema exactly.",
                                        }
                                    ],
                                }
                                result = await upstream(repair, n, chaos)
                                account(result)
                                try:
                                    validate(
                                        json.loads(
                                            clean(result)["choices"][0]["message"][
                                                "content"
                                            ]
                                        ),
                                        schema,
                                    )
                                except (
                                    ValueError,
                                    TypeError,
                                    ValidationError,
                                    KeyError,
                                    IndexError,
                                ):
                                    raise HTTPException(502, "Schema repair exhausted")
                        break
                    except (
                        httpx.HTTPError,
                        RuntimeError,
                        ValidationError,
                        ValueError,
                        KeyError,
                    ) as exc:
                        if repaired:
                            raise HTTPException(502, "Schema repair failed")
                        result = None
                        if chaos != n:
                            if retryable(exc):
                                breakers[n].failure()
                            else:
                                breakers[n].release()
                        if (
                            not retryable(exc)
                            or chaos == n
                            or breakers[n].opened is not None
                        ):
                            break
                        if attempt == 0:
                            await asyncio.sleep(0.1 * 2**attempt)
                if result is not None:
                    break
            if result is None:
                raise HTTPException(503, "All providers unavailable")
            result = clean(result)
            if eligible and not trace["fallback"]:
                cache[tid] = [
                    (e, k, v, r) for e, k, v, r in cache[tid] if e > time.monotonic()
                ][-199:] + [
                    (time.monotonic() + team["ttl"], key, vector, json.dumps(result))
                ]
            if sig and sv is not None and not trace["fallback"]:
                semantic_cache[tid] = [
                    (e, k, v, r)
                    for e, k, v, r in semantic_cache[tid]
                    if e > time.monotonic()
                ][-199:] + [
                    (time.monotonic() + team["ttl"], sig[0], sv, json.dumps(result))
                ]
        if body.get("stream"):

            async def events():
                for choice in result["choices"]:
                    msg = choice["message"]
                    delta = {
                        k: v
                        for k, v in msg.items()
                        if k in ("role", "content", "tool_calls") and v is not None
                    }
                    if "tool_calls" in delta:
                        delta["tool_calls"] = [
                            {"index": i, **x} for i, x in enumerate(delta["tool_calls"])
                        ]
                    for d, finish in [
                        (delta, None),
                        ({}, choice.get("finish_reason", "stop")),
                    ]:
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "id": result.get("id", trace["id"]),
                                    "object": "chat.completion.chunk",
                                    "created": int(time.time()),
                                    "model": result.get("model", "auto"),
                                    "choices": [
                                        {
                                            "index": choice.get("index", 0),
                                            "delta": d,
                                            "finish_reason": finish,
                                        }
                                    ],
                                }
                            )
                            + "\n\n"
                        )
                if body.get("stream_options", {}).get("include_usage"):
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "id": result.get("id", trace["id"]),
                                "object": "chat.completion.chunk",
                                "created": int(time.time()),
                                "model": result.get("model", "auto"),
                                "choices": [],
                                "usage": result.get("usage", {}),
                            }
                        )
                        + "\n\n"
                    )
                yield "data: [DONE]\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")
        return result
    except BaseException:
        trace["error"] = True
        raise
    finally:
        if reserved:
            await app.state.ledger.submit(
                ledger.settle, reserved, trace["inr"], trace["tokens"]
            )
        trace["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
        try:
            queue.put_nowait(trace)
        except asyncio.QueueFull:
            dropped += 1


@app.get("/api/metrics")
async def metrics(x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        rows = [
            json.loads(r[0])
            for r in c.execute("SELECT data FROM traces ORDER BY ts,id")
        ]
    out = {}
    for team in set(r["team"] for r in rows):
        rr = [r for r in rows if r["team"] == team]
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
        "dropped_traces": dropped,
        "recent_traces": rows[-50:],
    }


@app.post("/api/prompts/{name}/{version}")
async def prompt(name: str, version: int, data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        if (
            not isinstance(data.get("template"), str)
            or not 0 < len(data["template"]) <= 10000
        ):
            raise HTTPException(422, "Invalid template")
        if c.execute(
            "SELECT 1 FROM prompts WHERE name=? AND version=?", (name, version)
        ).fetchone():
            raise HTTPException(409, "Version exists")
        c.execute(
            "INSERT INTO prompts VALUES(?,?,?,0)", (name, version, data["template"])
        )
    return {"ok": True}


@app.post("/api/prompts/{name}/{version}/promote")
async def promote(name: str, version: int, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        if not c.execute(
            "SELECT 1 FROM prompts WHERE name=? AND version=?", (name, version)
        ).fetchone():
            raise HTTPException(404)
        c.execute("UPDATE prompts SET active=(version=?) WHERE name=?", (version, name))
    return {"ok": True}


@app.post("/api/datasets/{name}")
async def dataset(name: str, data: dict, x_admin_key: str = Header("")):
    admin(x_admin_key)
    items = data.get("items")
    if (
        not isinstance(items, list)
        or not 1 <= len(items) <= 100
        or any(
            not isinstance(i, dict)
            or any(
                not isinstance(i.get(k), str) or not 0 < len(i[k]) <= 4000
                for k in ("question", "expected")
            )
            for i in items
        )
    ):
        raise HTTPException(422, "Invalid dataset")
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO datasets VALUES(?,?)", (name, json.dumps(items))
        )
    return {"ok": True}


async def gateway_call(key, body):
    # Reference workloads use the public gateway contract, not provider adapters.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gateway", timeout=90
    ) as client:
        r = await client.post(
            "/v1/chat/completions",
            json=body,
            headers={"Authorization": "Bearer " + key},
        )
        if r.is_error:
            raise HTTPException(r.status_code, "Gateway request failed")
        return r.json()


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
    token = worker_team.set(team)
    try:
        index = 0
        for version, template in plan["versions"]:
            for name, model in plan["models"]:
                provider = PROVIDERS[name]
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
        worker_team.reset(token)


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


@app.post("/api/runs")
async def eval_run(
    data: dict, authorization: str = Header(""), x_admin_key: str = Header("")
):
    admin(x_admin_key)
    team = auth(authorization)
    rid = secrets.token_hex(8)
    if not isinstance(data.get("dataset"), str) or not isinstance(
        data.get("prompt", "refund"), str
    ):
        raise HTTPException(400, "Dataset and prompt required")
    with db() as c:
        ds = c.execute(
            "SELECT items FROM datasets WHERE name=?", (data["dataset"],)
        ).fetchone()
        versions = c.execute(
            "SELECT version,template FROM prompts WHERE name=? AND version IN (1,2) ORDER BY version",
            (data.get("prompt", "refund"),),
        ).fetchall()
        if not ds or len(versions) != 2:
            raise HTTPException(400, "Dataset and versions 1,2 required")
        models = [(n, p[2]) for n, p in PROVIDERS.items() if p[0]]
        if not models:
            raise HTTPException(503, "No providers")
        plan = dict(
            items=json.loads(ds[0]), versions=list(map(tuple, versions)), models=models
        )
        c.execute("INSERT INTO runs VALUES(?,?,?)", (rid, "running", "[]"))
        c.execute("INSERT INTO jobs VALUES(?,?,?)", (rid, team["id"], json.dumps(plan)))
    return {"run_id": rid}


@app.get("/api/prompts/{name}")
async def list_versions(name: str, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        return {
            "versions": [
                dict(row)
                for row in c.execute(
                    "SELECT version,active,template FROM prompts WHERE name=? ORDER BY version",
                    (name,),
                )
            ]
        }


@app.get("/api/runs/{rid}")
async def get_run(rid: str, x_admin_key: str = Header("")):
    admin(x_admin_key)
    with db() as c:
        r = c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return {"status": r["status"], "results": json.loads(r["data"])}


ORDERS = {
    "T100": {"paid": True, "eligible": True, "amount": 499},
    "T101": {"paid": True, "eligible": False, "amount": 199},
}


@app.post("/api/refund")
async def refund(data: dict, authorization: str = Header("")):
    team = auth(authorization)
    key = authorization.removeprefix("Bearer ")
    if (
        not isinstance(data.get("question"), str)
        or not 0 < len(data["question"]) <= 4000
    ):
        raise HTTPException(422, "Invalid question")
    with db() as c:
        template = c.execute(
            "SELECT template FROM prompts WHERE name='refund' AND active=1"
        ).fetchone()[0]
    messages = [
        {
            "role": "system",
            "content": template.replace(
                "{question}", "Use tools; this is a mock refund simulation."
            ),
        },
        {"role": "user", "content": data["question"]},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                },
            },
        }
        for name, desc in [
            ("lookup_order", "Look up order"),
            ("simulate_refund", "Simulate eligible refund"),
        ]
    ]
    for _ in range(5):
        r = await gateway_call(
            key, {"model": "auto", "messages": messages, "tools": tools}
        )
        m = r["choices"][0]["message"]
        messages.append(m)
        if not m.get("tool_calls"):
            return {"answer": m.get("content")}
        for call in m["tool_calls"]:
            f = call["function"]
            try:
                args = json.loads(f["arguments"])
                oid = args["order_id"]
                if not isinstance(oid, str):
                    raise ValueError()
            except (ValueError, TypeError, KeyError):
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": '{"error":"invalid arguments"}',
                    }
                )
                continue
            order = ORDERS.get(oid)
            result = (
                order
                if f["name"] == "lookup_order"
                else refund_once(db, team["id"], oid, order)
                if f["name"] == "simulate_refund"
                else {"error": "unknown tool"}
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result),
                }
            )
    raise HTTPException(502, "Agent tool limit reached")


@app.get("/", response_class=HTMLResponse)
async def home():
    from pathlib import Path

    return Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")


async def native_chat(body, authorization, chaos_header):
    global dropped
    start = time.monotonic()
    team = auth(authorization)
    tid = team["id"]
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        raise HTTPException(400, "messages required")
    raw = json.dumps(body["messages"], ensure_ascii=False).lower()
    if any(str(t).lower() in raw for t in json.loads(team["topics"]) if t):
        raise HTTPException(400, "Blocked topic")
    body = clean(body)
    pinned = body.pop("tomato_eval_provider", None)
    names = order_providers(team["policy"], body.get("model", "auto"))
    assigned = experiments.assign(tid, body, names, pinned)
    if pinned is not None:
        if pinned not in names:
            raise HTTPException(422, "Invalid evaluation provider")
        names = [pinned]
    if not names:
        raise HTTPException(503, "No configured providers")
    chaos = (
        chaos_header.removeprefix("fail-provider=")
        if os.getenv("ENABLE_EVAL_HOOKS", "").lower() == "true"
        else ""
    )
    est_tokens = len(json.dumps(body)) + int(
        body.get("max_tokens", body.get("max_completion_tokens", 1024))
    )
    estimate = est_tokens * max(max(PROVIDERS[n][3:]) for n in names) / 1000 * 2
    await app.state.ledger.submit(ledger.admit, team)
    reserved = await app.state.ledger.submit(
        ledger.reserve, team, estimate, est_tokens * 2
    )
    trace = {
        "id": secrets.token_hex(12),
        "team": tid,
        "route": team["policy"],
        "provider": None,
        "tokens": 0,
        "inr": 0,
        "cache_hit": False,
        "fallback": False,
        "error": False,
        "assigned": assigned,
        "usage_reported": False,
    }
    provider_wait = 0.0

    async def pull(source):
        nonlocal provider_wait
        before = time.monotonic()
        try:
            return await anext(source)
        finally:
            provider_wait += time.monotonic() - before

    async def finish():
        global dropped
        await app.state.ledger.submit(
            ledger.settle, reserved, trace["inr"], trace["tokens"]
        )
        trace["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
        trace["upstream_wait_ms"] = round(provider_wait * 1000, 2)
        trace["gateway_ms"] = round(
            (time.monotonic() - start - provider_wait) * 1000, 2
        )
        try:
            queue.put_nowait(trace)
        except asyncio.QueueFull:
            dropped += 1

    source = None
    first = None
    chosen = None
    try:
        for i, n in enumerate(names):
            if chaos == n or not breakers[n].acquire():
                continue
            p = PROVIDERS[n]
            payload = {
                **body,
                "model": p[2],
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if "max_completion_tokens" not in payload:
                payload.setdefault("max_tokens", 1024)
            for attempt in range(2):
                source = chunks(
                    app.state.client,
                    p[1] + "/chat/completions",
                    {"Authorization": "Bearer " + p[0]},
                    payload,
                )
                try:
                    first = await pull(source)
                    chosen = n
                    trace["provider"] = n
                    trace["fallback"] = i > 0
                    break
                except (
                    httpx.HTTPError,
                    RuntimeError,
                    ValueError,
                    StopAsyncIteration,
                ) as exc:
                    await source.aclose()
                    source = None
                    if retryable(exc):
                        breakers[n].failure()
                    else:
                        breakers[n].release()
                    if not retryable(exc) or breakers[n].opened is not None:
                        break
                    if attempt == 0:
                        await asyncio.sleep(0.1 * 2**attempt)
            if chosen:
                break
        if not chosen:
            raise HTTPException(503, "All providers unavailable")
    except BaseException:
        trace["error"] = True
        if source:
            await source.aclose()
        await finish()
        raise

    async def events():
        p = PROVIDERS[chosen]

        def event(obj):
            u = obj.get("usage")
            if u:
                a, b = usage(u, est_tokens)
                trace["tokens"] = a + b
                trace["inr"] = (a * p[3] + b * p[4]) / 1000
                trace["usage_reported"] = True
            if (
                not obj.get("choices")
                and u
                and not body.get("stream_options", {}).get("include_usage")
            ):
                return None
            return "data: " + json.dumps(clean(obj)) + "\n\n"

        try:
            guards = {}
            arguments = {}
            templates = {}
            size = 0

            async def incoming():
                yield first
                while True:
                    try:
                        obj = await pull(source)
                    except StopAsyncIteration:
                        return
                    yield obj

            def flush_fields(idx, base):
                delta = {}
                if idx in guards:
                    tail = guards.pop(idx).flush()
                    if tail:
                        delta["content"] = tail
                calls = []
                for key in list(arguments):
                    if key[0] == idx:
                        calls.append(
                            {
                                "index": key[1],
                                "function": {"arguments": redact(arguments.pop(key))},
                            }
                        )
                if calls:
                    delta["tool_calls"] = calls
                if delta:
                    return {
                        **base,
                        "choices": [
                            {"index": idx, "delta": delta, "finish_reason": None}
                        ],
                    }

            async for obj in incoming():
                size += len(json.dumps(obj))
                if size > 1000000:
                    raise RuntimeError("Stream exceeds safety limit")
                base = {k: v for k, v in obj.items() if k not in ("choices", "usage")}
                for choice in obj.get("choices", []):
                    d = choice.get("delta", {})
                    idx = choice.get("index", 0)
                    templates[idx] = base
                    if isinstance(d.get("content"), str):
                        d["content"] = guards.setdefault(idx, Guard()).feed(
                            d["content"]
                        )
                    for tool in d.get("tool_calls", []):
                        f = tool.get("function", {})
                        if isinstance(f.get("arguments"), str):
                            key = (idx, tool.get("index", 0))
                            arguments[key] = arguments.get(key, "") + f.pop("arguments")
                    if choice.get("finish_reason") is not None:
                        if d.get("content") or d.get("tool_calls"):
                            yield event(
                                {**base, "choices": [dict(choice, finish_reason=None)]}
                            )
                            choice["delta"] = {}
                        tail = flush_fields(idx, base)
                        if tail:
                            yield event(tail)
                out = event(obj)
                if out:
                    yield out
            for idx, base in templates.items():
                tail = flush_fields(idx, base)
                if tail:
                    yield event(tail)
            breakers[chosen].success()
            latency[chosen] = 0.8 * latency[chosen] + 0.2 * (time.monotonic() - start)
            yield "data: [DONE]\n\n"
        except Exception:
            trace["error"] = True
            breakers[chosen].failure()
            yield (
                "data: "
                + json.dumps(
                    {
                        "error": {
                            "message": "Upstream stream interrupted",
                            "type": "upstream_error",
                        }
                    }
                )
                + "\n\n"
            )
        finally:
            breakers[chosen].release()
            await source.aclose()
            if not trace["usage_reported"]:
                trace["tokens"] = est_tokens * 2
                trace["inr"] = estimate
            await finish()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
