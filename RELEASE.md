# Release candidate 2 · 26 December
Start with README.md. This build supersedes RC1. Test evidence is in docs/progress/rc2-tests.txt. All provider calls in pytest use simulated transports. The separate browser and MCP checks used a real local server with zero configured LLMs.

## Tested locally
- 61 tests passed. test_candidate.py checks the recovered AccioJob contract for provider listing, team creation with RPM, budget and topic restrictions, bearer authentication, auto and unknown model routing, and injected provider failure. test_gateway.py covers tools and SSE. The participant portal evaluator itself has not run.
- Chromium 131 listed versions, promoted refund v2 and rolled back to v1. The local MCP SDK client initialized the stdio server and invoked all three read-only tools.
- A/B tests force both assignment extremes, check stable team allocation and preserve explicit routing. Metrics are grouped by original assignment, including fallbacks. Hindi numeral support covers phone and Aadhaar patterns, not unrestricted Hindi text.
- In the recorded 50-stream synthetic run the gateway p95 was 250.58 ms. This misses the 50 ms target. The measurement subtracts time awaiting the provider iterator from handler time through settlement. It excludes HTTP ingress and earlier validation. Results fluctuate with local scheduling and disk activity.

## Before submission
Check both public links from a signed-out browser. Confirm the repository creation window and controlled evaluator access. Run verify_host.py and confirm live tool calls, semantic cache hit and isolation, budget limits and traces. The default cache uses domain vectors. The optional neural image needs network access during build and sufficient memory. Neither image was built locally. No live deployment, external CI, provider results or judge score are claimed.
