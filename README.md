# Tomato AI Platform
A FastAPI gateway for team-level LLM routing, budgets and evaluation. The demo uses synthetic orders. It never transfers money.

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
Set AB_GEMINI_PERCENT to an integer 0–100 to assign auto requests by stable team hash. Leave blank for policy routing and evaluation. Explicit models and pinned evaluation requests are exempt. Experiments bypass cache. GET /api/metrics reports requests, errors, fallbacks, mean latency and estimated cost in experiments.

Install requirements-mcp.txt separately with pip. Configure a trusted local MCP client to run python with the absolute path to scripts/mcp_server.py using stdio. Supply TOMATO_BASE_URL and ADMIN_KEY via its secure environment. Tools health, usage and routing_metrics return aggregate information only.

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
