# Architecture and walkthrough

## Request flow

```mermaid
flowchart TD
    UI[Dashboard] --> API[Admin and registry routes]
    UI --> Agent[Refund agent]
    API --> DB[(SQLite)]
    DB --> Worker[Evaluation worker]
    Worker --> Gateway[Chat gateway]
    Agent --> Gateway
    Agent --> DB
    Client[Team client] --> Gateway
    Gateway --> Policy[Auth, limits and redaction]
    Policy --> Cache[Team cache]
    Cache -->|Miss| Ledger[Budget reservation]
    Ledger --> DB
    Ledger --> Router[Routing and circuit breakers]
    Router --> Groq
    Router --> Gemini
    Cache -->|Hit| Result[Response]
    Groq --> Result
    Gemini --> Result
    Result --> Queue[Trace queue]
    Queue --> Writer[Background writer]
    Writer --> DB
```

## Data model and trade-offs

| Records | Identity and purpose |
| --- | --- |
| teams | Team ID, unique key hash, quotas, policy, cache configuration, optional A/B percentage and usage counters |
| admissions, holds | IDs keyed to team, for rolling request counts and outstanding reservations |
| refunds | Unique team and order pair. The order catalog is synthetic and held in code. |
| prompts, datasets | Name and version select a template. Dataset name selects JSON examples. |
| jobs, runs | Shared run ID links a frozen evaluation plan to status and checkpointed results. |
| traces | Request ID, team, timestamp and JSON telemetry. A time index supports the dashboard. |

One process keeps queue coordination and startup reconciliation simple. A process restart with the database intact can recover jobs. Replacing the filesystem removes recovery data. The public free deployment has this limitation.

## Where does the hot path end?
FastAPI validates the request and bearer key. SQLite stores team policies and hashed keys. The gateway checks rate, topic, PII and budget constraints, routes HTTP requests via httpx, filters responses and settles usage. Ordinary SSE holds three trailing words for cross-chunk redaction. Tool arguments wait for completion. Schema output is buffered for validation and one repair. The stream sends DONE before final settlement. Trace storage runs separately in batches through a bounded in-memory queue. A crash or overflow can lose traces. Metrics read persisted traces.

## How does the breaker recover?
Each process tracks retryable failures per provider. Three failures open the circuit. After 30 seconds one probe can enter. Success resets the breaker and another failure restarts cooldown. Fallback happens before the first upstream event. Replaying a partly delivered response could duplicate content or tool actions.

## How do we avoid wrong cache hits?
The team, request context, TTL and deterministic settings constrain reuse. Approximate reuse requires a single public FAQ with the exact prefix and excludes selected sensitive terms and digits. An ordered synonym signature guards against reversed routes before comparing vectors. Domain vectors map synonyms to shared sparse coordinates. An optional local neural model supplies normalized embeddings. Cosine must meet at least 0.96 and the team's threshold. Similarity cannot establish factual equivalence. Use a zero TTL for volatile data. Streaming bypasses cache.

## What breaks first at ten times the traffic?
Likely limits include provider quotas, SQLite writes and the trace queue. Profile each separately. Concurrent ledger operations share a transaction with a savepoint per operation. Native streams combine admission and reservation while still recording an admitted request when its budget is denied. The event-loop authentication path reuses a connection with fresh reads and no cached credentials. Results are released after commit. Exclusive startup charges leftover holds once at estimated cost. This can overcharge. Before scaling horizontally, migrate accounting to a shared transactional store, add worker leases and move traces to durable storage.

## Control plane and agent
Version activation changes the selected template in SQLite. The refund agent uses the gateway through ASGI and checks synthetic order eligibility with a unique team/order record. Evaluation jobs snapshot the dataset, versions, model IDs and team ID in SQLite. One in-process worker uses a task-local team identity without persisting a bearer token. Startup resumes checkpointed jobs. Legacy runs without a plan become interrupted. A crash between an upstream call and checkpoint can repeat that call. Provider errors mark the run failed. A separate worker service and automatic retry of failed jobs are outside this build.

## Experiments and integrations
Experiment assignment precedes provider selection for auto requests and preserves fallback order. An admin can update team limits, cache policy, A/B percentage and key hash without deployment. Key rotation invalidates old credentials for new requests. Admin responses omit key hashes.

A client explicitly requests shadow comparison only for short public FAQ text. Once a primary result is available, an in-memory queue passes a bounded job to a single worker. The candidate is pinned through the same gateway contract with the original team identity, so its request is independently admitted and charged. Primary responses do not wait for comparison. No raw prompts or responses are persisted in the report; the bounded queue and recent reports are lost on restart. Normal traffic is unaffected. Text agreement cannot establish correctness.

The read-only local MCP server uses authenticated HTTP for aggregate metrics, including previous-day IST spend. Compose maps the single gateway to a persistent SQLite volume.

## Metrics window

The metrics endpoint reads the latest 10,000 persisted traces across all teams using an index on timestamp and ID. It groups them by team and returns the latest 50 in chronological order. Experiment totals use the same window. A quiet team can drop out of the dashboard. Budget enforcement uses the separate durable ledger. The query limit does not delete stored traces or cap database growth.
