"""Authenticated live gateway smoke test. Run only with explicit opt-in; consumes quota."""

import os
import sys

import httpx


def main():
    base = os.environ["TOMATO_BASE_URL"].rstrip("/")
    if not base.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
        raise SystemExit("HTTPS required for remote credentials")
    headers = {"Authorization": "Bearer " + os.environ["TOMATO_TEAM_KEY"]}
    with httpx.Client(base_url=base, headers=headers, timeout=90) as c:
        for provider in ("groq", "gemini"):
            payload = {
                "model": provider,
                "tomato_eval_provider": provider,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "max_tokens": 32,
                "temperature": 0,
            }
            r = c.post("/v1/chat/completions", json=payload)
            r.raise_for_status()
            result = r.json()
            if not result["choices"][0]["message"].get("content"):
                raise RuntimeError("Empty response")
            print("PASS: " + provider + " nonstream; model=" + str(result.get("model")))
        # Native streaming uses routing, so this does not prove both providers stream.
        payload = {
            "model": "auto",
            "messages": [{"role": "user", "content": "Say hello."}],
            "max_tokens": 32,
            "stream": True,
        }
        with c.stream("POST", "/v1/chat/completions", json=payload) as r:
            r.raise_for_status()
            lines = list(r.iter_lines())
        if "data: [DONE]" not in lines or not any("content" in line for line in lines):
            raise RuntimeError("Incomplete stream")
        print("PASS: routed SSE stream")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, httpx.HTTPError, RuntimeError, ValueError) as exc:
        print("FAIL: " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
