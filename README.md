# Tomato AI Platform
A FastAPI gateway for team-level LLM routing, budgets and evaluation. The demo uses synthetic orders. It never transfers money.

[Live dashboard](https://tomato-ai-platform-ii5o.onrender.com/) · [API reference](https://tomato-ai-platform-ii5o.onrender.com/docs) · [Architecture](ARCHITECTURE.md) · [Test evidence](docs/test-results.txt)

## Evaluator quick start

There is no shared admin login. With `ENABLE_EVAL_HOOKS=true`, request a short demo session using a new team key. The key is scoped to that team. The commands below require Bash, curl and Python. They do not print the key or call a model.

```bash
BASE=https://tomato-ai-platform-ii5o.onrender.com
curl -fsS "$BASE/api/eval/providers"
TEAM_KEY=$(curl -fsS -H 'Content-Type: application/json' -d '{"rpm":10,"budget_inr":5}' "$BASE/api/eval/team" | python -c 'import sys,json; print(json.load(sys.stdin)["api_key"])')
```

A 404 on the provider list means the test routes are disabled on this build. For a local test run, export `ENABLE_EVAL_HOOKS=true` before starting Uvicorn and set BASE to the local server. Keep keys private. Use the team key as a bearer token for chat. In the dashboard, paste a team key into Provider checks. Try “Can I refund order T100?”, then “Refund T100” twice. Only the first explicit instruction should record a simulated ₹499 refund. T101 is ineligible and T999 is unknown. Use synthetic data only.

## Feature status and evidence

| Area | Evidence and limits |
| --- | --- |
| Providers and agent | Live Groq and Gemini text checks and five refund scenarios passed on December 26. The database decides eligibility and prevents duplicate records per team and order. |
| Control plane | Live trace metrics loaded. Prompt v2 was promoted and v1 restored without redeployment. Background comparisons use substring scoring. |
| Streaming, resilience and guardrails | Simulated upstream tests cover SSE, tools, retries, fallback, limits, PII and schema repair. A live chaos fallback was previously demonstrated; the new optional-feature regression suite uses simulated providers. |
| Cache | Deterministic FAQ requests can reuse domain embeddings. Tools and pinned provider checks bypass caching. See the reproducible example below. |
| Storage | The free demo uses temporary SQLite storage. Teams, limits, traces and simulated refunds can reset on sleep or redeploy. Use a persistent volume for durable operation. |
| Optional features | Admin team configuration and key rotation, per-team A/B routing, opt-in shadow comparison, local MCP and Hindi numeral/spoken-digit patterns. See limitations below. |

### Load test

Run `python -m pytest -q -s tests/performance`. After combining stream admission and reservation and reusing the event-loop authentication connection, three isolated 50-stream ASGI runs reported p95 gateway overhead of **26.91, 30.23 and 52.09 ms** with simulated upstreams. The full regression run measured 82.60 ms. The 50 ms target is not consistently met. The handler subtracts measured upstream iterator wait from elapsed time through settlement, excluding network ingress. The full-suite threaded test measured 337.02 ms end to end. These results do not establish hosted capacity.

### AI usage log

- ChatGPT and Codex assisted with implementation, refactoring, test generation, documentation and deployment debugging.
- Live testing exposed provider access failures. The model defaults were changed and both endpoints were retested with real keys.
- AI-assisted final optional-feature pass added team administration, A/B controls, opt-in shadow comparisons, Hindi patterns and MCP tool checks. Local tests used mock providers.
- A model-generated refund answer contradicted the observed state. The service now checks explicit intent, matches the order and generates receipts from database results. The participant repeated the five cases in the deployed UI.

## Run locally
Use Python 3.11 or 3.12. Set environment variables in your shell or host secret manager using .env.example as a reference. The server does not automatically load a .env file.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python -m uvicorn app:app --workers 1 --port 8000
```

Open / for the dashboard and /docs for request schemas. Set ADMIN_KEY to an independently generated secret. Configure GROQ_API_KEY and GEMINI_API_KEY, available model IDs and verified INR prices per thousand tokens. Default prices are illustrative. Set a provider-side quota as well. Use synthetic data only. Protect the admin UI with HTTPS.

## Deploy
Build with `docker build -t tomato .`. Run one instance with one worker, PORT set by the host, and a persistent writable volume at /data. The image uses a non-root user and DB_PATH=/data/tomato.db. Avoid overlapping restarts. Keep the service available through January 31, 2027. The default image uses a small domain vocabulary. For optional neural embeddings install requirements-semantic.txt and configure SEMANTIC_MODEL with a trusted local sentence-transformer directory before startup. The default image does not include those weights or dependencies.

## Verify and demonstrate

The dashboard shows configuration at page load. For live text checks, enter a team key or enter your admin key and choose **Create demo team**. Choose **Check Groq and Gemini** to send separate uncached requests. These consume provider quota. Streaming and tool calls require separate checks.

1. Run `python scripts/deploy_check.py https://YOUR-HOST`. A count of two shows configuration only.
2. In the private admin session use POST /api/teams with X-Admin-Key and {}. Save the returned api_key privately. Use Authorization Bearer with that key for gateway calls. Never place credentials in URLs.
3. Set TOMATO_BASE_URL and TOMATO_TEAM_KEY in your shell. Run `python scripts/live_check.py` only with quota available. It calls both providers and a routed stream.
4. POST /v1/chat/completions with the body below. Repeat with “Describe delivery costs” after the same prefix. Use the dashboard to inspect traces and cache hits.
```json
{"model":"auto","temperature":0,"messages":[{"role":"user","content":"Public FAQ: Explain shipping fees"}]}
```
5. Ask the dashboard to refund T100 twice and compare with T101. Check actual tool traces and persisted decisions. Model responses can vary. Use the version panel to promote refund v2 and restore v1.
6. With the admin header POST /api/datasets/demo with {"items":[{"question":"What is two plus two?","expected":"4"}]}. With admin and team headers POST /api/runs with {"dataset":"demo"}. Poll GET /api/runs/{rid} with the admin header. The evaluator uses substring matching, so inspect results manually.
7. Only in a quota-controlled judging environment set ENABLE_EVAL_HOOKS=true for POST /api/eval/team, GET /api/eval/providers and X-Tomato-Chaos set to fail-provider=groq. Team creation becomes public. Test with model groq to observe fallback. Disable hooks after judging.

Read ARCHITECTURE.md and RELEASE.md before publishing. Latest local test evidence is in docs/test-results.txt.

## Docker Compose deployment
On a Linux host with Docker Compose and a persistent disk, copy .env.example to .env and configure the two provider keys, current model IDs, verified prices and a random ADMIN_KEY. Keep secrets off GitHub. Set ENABLE_EVAL_HOOKS=true during controlled judging with quotas. Set TOMATO_TARGET=neural to build the optional MiniLM image for embedding-based caching. It downloads weights at build time. Use Docker BuildKit. Run docker compose up -d --build. The service binds to localhost on port 8000. Configure your host's HTTPS reverse proxy to forward to that port with streaming buffering disabled. Use one replica and preserve the state volume.

Run python scripts/verify_host.py https://YOUR-HOST from your trusted machine. Enter the admin key at its hidden prompt. It creates a test team and consumes quota for four requests, checking text and streaming separately on each provider. It does not submit anything. Use synthetic data for the other demonstrations above.


## Optional modules
**Team administration.** Enter the private admin key, load teams and select an existing team or New team. Configure RPM, INR and token budgets, routing policy, blocked topics, cache TTL and threshold. Save settings without redeploying. Rotate a selected key only when intended, since the old key then stops authenticating. Keys are returned once and stored only as hashes on the server.

**A/B routing.** Choose a team-level Gemini percentage (0–100) or leave it blank to inherit AB_GEMINI_PERCENT. Leaving both blank uses policy routing. Only auto requests enter the stable team-hash assignment; explicit models and pinned calls are exempt. Experiments bypass the cache. Refresh metrics to see requests, errors, fallbacks, latency and estimated cost per assigned provider.

**Shadow traffic.** With a demo team key, choose Run synthetic shadow comparison. Equivalently, submit a short, single-user, non-streaming public FAQ request with `X-Tomato-Shadow: true`. It bypasses cache, returns the primary response and queues one candidate request using the other configured provider through the gateway. No tools, structured outputs, detected PII or fallback responses are mirrored. Use public synthetic questions only. Both calls count against the same team/global limits. The single worker has a bounded 16-job queue and keeps the latest 100 comparison records in memory (lost on restart). Metrics report primary/candidate latency, estimated cost and normalized text similarity, which is not an accuracy score. No prompt or answer is retained in the comparison report. This is opt-in and normal traffic is unaffected.

**MCP.** Install requirements-mcp.txt separately. Configure a trusted local MCP client to run Python with the absolute path to scripts/mcp_server.py using stdio. Supply TOMATO_BASE_URL and ADMIN_KEY via its secure environment. Tools health, usage, routing_metrics and top_spending_team_yesterday return aggregate data through HTTPS. The yesterday tool uses the preceding IST calendar day and persisted traces; no hosted MCP endpoint is provided.

**Hindi PII.** In addition to mixed Hindi/ASCII numbers, support Hindi email addresses and explicitly labelled Hindi phone/Aadhaar identifiers written as separated digit words. This is bounded pattern detection, including stream buffering, not comprehensive Hindi NER.

## Repository guide

| Directory | Responsibility |
| --- | --- |
| `app/api` | Chat, team administration, metrics and prompt registry routes |
| `app/core` and `app/database` | Runtime lifecycle, authentication and SQLite initialization |
| `app/providers` and `app/services` | Provider requests, routing, streaming, caching and budgets |
| `app/guardrails` | Request validation and PII redaction |
| `app/workers` and `app/agents` | Background evaluations, trace writes and the refund demo |
| `app/static` | Dashboard HTML, styles and JavaScript |
| `scripts` | Deployment checks and the optional MCP server |
| `tests` | Unit, integration and simulated performance tests |

Run `python -m pytest -q -s tests/performance` to see timings. Dashboard metrics summarize the latest 10,000 persisted traces across teams. Budget enforcement is independent of this window.
