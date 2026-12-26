# Release verification

## Local checks

- All 61 baseline tests passed. The reorganized suite passed 63 tests with simulated providers, including new checks for static assets and the metrics window. See [test output](docs/test-results.txt).
- The OpenAPI schema matched the baseline across 14 paths. Local Uvicorn served the dashboard, scripts, stylesheet, API docs and health endpoint with zero providers configured.
- See tests/integration/test_deployment.py for the evaluator contract checks. The competition evaluator has not run.
- A/B tests force both assignment extremes, check stable team allocation and preserve explicit routing. Metrics are grouped by original assignment, including fallbacks. Hindi numeral support covers phone and Aadhaar patterns, not unrestricted Hindi text.
- In the recorded 50-stream synthetic run the gateway p95 was 152.39 ms. This misses the 50 ms target. The measurement subtracts time awaiting the provider iterator from handler time through settlement. It excludes HTTP ingress and earlier validation. Results fluctuate with local scheduling and disk activity.

## Before submission
Check both public links from a signed-out browser. Confirm the repository creation window and controlled evaluator access. Run scripts/verify_host.py and confirm live tool calls, semantic cache hit and isolation, budget limits and traces. The default cache uses domain vectors. The optional neural image needs network access during build and sufficient memory. Neither image was built locally. No live deployment, external CI, provider results or judge score are claimed.
