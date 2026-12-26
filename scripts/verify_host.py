"""Interactive, quota-consuming verification. No secrets in shell history or output."""

import json
import sys
from getpass import getpass

import httpx


def verify(client, admin):
    health = client.get("/health")
    health.raise_for_status()
    if health.json().get("configured_providers") != 2:
        raise RuntimeError("Configure both provider keys on the server")
    team = client.post(
        "/api/teams", headers={"X-Admin-Key": admin}, json={"rpm": 20, "budget_inr": 20}
    )
    team.raise_for_status()
    headers = {"Authorization": "Bearer " + team.json()["api_key"]}
    for provider in ("groq", "gemini"):
        body = dict(
            model=provider,
            tomato_eval_provider=provider,
            messages=[dict(role="user", content="Reply with the word hello.")],
            max_tokens=256,
        )
        r = client.post("/v1/chat/completions", headers=headers, json=body)
        r.raise_for_status()
        if not (r.json()["choices"][0]["message"].get("content") or "").strip():
            raise RuntimeError(provider + " returned an empty message")
        done = False
        text = []
        with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=headers,
            json={**body, "stream": True},
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line == "data: [DONE]":
                    done = True
                    break
                if line.startswith("data:"):
                    chunk = json.loads(line[5:])
                    if "error" in chunk:
                        raise RuntimeError(provider + " stream failed")
                    for choice in chunk.get("choices", []):
                        text.append(choice["delta"].get("content") or "")
        if not done or not "".join(text).strip():
            raise RuntimeError(provider + " stream incomplete")
        print(provider, "passed text and SSE checks")


if __name__ == "__main__":
    url = httpx.URL(sys.argv[1])
    if url.scheme != "https" and not (
        url.scheme == "http" and url.host in ("127.0.0.1", "localhost")
    ):
        sys.exit("HTTPS required")
    print("Creates a test team and consumes provider quota. Use only your own host.")
    with httpx.Client(base_url=url, trust_env=False, timeout=90) as client:
        try:
            verify(client, getpass("Host admin key: "))
        except httpx.HTTPStatusError as e:
            sys.exit(f"HTTP {e.response.status_code} at {e.request.url.path}")
