"""Read-only deployment preflight; never prints secrets."""

import os, sys
import httpx


def check(base):
    with httpx.Client(base_url=base, timeout=15) as client:
        health = client.get("/health")
        health.raise_for_status()
        assert health.json()["status"] == "ok"
        assert client.get("/").status_code == 200
        assert "/v1/chat/completions" in client.get("/openapi.json").json()["paths"]
        assert (
            client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "hello"}],
                },
            ).status_code
            == 401
        )
        assert client.get("/api/metrics").status_code == 401
        print("PASS: health, dashboard, OpenAPI, gateway and admin authentication")
        print("Configured providers:", health.json()["configured_providers"])
        return health.json()["configured_providers"]


if __name__ == "__main__":
    count = check(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000")
    if count < 2:
        print("BLOCKED: two configured providers required")
        sys.exit(2)
    print("Configuration only; live inference still requires separate tests.")
