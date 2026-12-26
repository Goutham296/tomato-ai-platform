# Release verification

## Local checks

- 91 local tests passed using simulated providers and an actual local MCP stdio handshake. See [test output](docs/test-results.txt).
- The existing evaluator paths and bearer authentication are covered by regression tests; additional admin and metrics endpoints extend the schema. Local Uvicorn served the dashboard, scripts, stylesheet, API docs and health endpoint with zero providers configured.
- See tests/integration/test_deployment.py for the evaluator contract checks. The competition evaluator has not run.
- A/B tests force both assignment extremes, check stable team allocation and preserve explicit routing. Metrics are grouped by original assignment, including fallbacks. Hindi numeral and labelled spoken-digit patterns cover phone and Aadhaar plus Hindi email syntax, with incremental stream regression checks. This is not unrestricted Hindi text recognition.
- The latest full-suite 50-stream synthetic run measured 82.60 ms gateway p95. Isolated runs after optimization measured 26.91, 30.23 and 52.09 ms. The 50 ms target is inconsistent. The measurement subtracts time awaiting the provider iterator from handler time through settlement. It excludes HTTP ingress and earlier validation. Results fluctuate with local scheduling and disk activity.

- Additional tests cover admin authentication, team edits, key rotation, per-team A/B outcome, quota-accounted shadow comparison, PII exclusion, prior-day spend and MCP tool discovery.

## Before submission
Check both public links from a signed-out browser. Confirm the repository creation window and controlled evaluator access. Run scripts/verify_host.py and confirm live tool calls, semantic cache hit and isolation, budget limits and traces. The default cache uses domain vectors. The optional neural image needs network access during build and sufficient memory. Neither image was built locally; the prior audited GitHub release passed a Docker build and startup check. See README for the live checks. The new build requires its own CI and hosted smoke check. Official judge scores remain unverified.
