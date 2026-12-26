"""Local read-only stdio interface. Never sends credentials to the LLM."""

import os

import httpx
from mcp.server.fastmcp import FastMCP

server = FastMCP("Tomato AI")


async def query(path):
    url = httpx.URL(os.environ.get("TOMATO_BASE_URL", "http://127.0.0.1:8000"))
    if url.scheme != "https" and not (
        url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("Remote hosts require HTTPS")
    headers = {} if path == "/health" else {"X-Admin-Key": os.environ["ADMIN_KEY"]}
    async with httpx.AsyncClient(
        base_url=url, headers=headers, timeout=10, trust_env=False
    ) as client:
        r = await client.get(path)
        r.raise_for_status()
        return r.json()


@server.tool()
async def health() -> dict:
    """Return gateway health and configured provider count."""
    return await query("/health")


@server.tool()
async def routing_metrics() -> dict:
    """Compare assigned provider groups without returning traces or keys."""
    return (await query("/api/metrics"))["experiments"]


@server.tool()
async def usage() -> dict:
    """Return aggregate request count, estimated spend and dropped traces."""
    data = await query("/api/metrics")
    teams = list(data["teams"].values())
    return dict(
        requests=sum(t["requests"] for t in teams),
        estimated_inr=sum(t["spend_inr"] for t in teams),
        dropped=data["dropped_traces"],
    )


@server.tool()
async def top_spending_team_yesterday() -> dict:
    """Return the team with the most estimated spend yesterday (IST)."""
    return await query("/api/metrics/yesterday")


if __name__ == "__main__":
    server.run(transport="stdio")
