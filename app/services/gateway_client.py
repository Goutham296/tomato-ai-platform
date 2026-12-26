import httpx
from fastapi import HTTPException

from app.core import runtime


async def gateway_call(key, body):
    # Reference workloads use the public gateway contract, not provider adapters.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=runtime.app),
        base_url="http://gateway",
        timeout=90,
    ) as client:
        r = await client.post(
            "/v1/chat/completions",
            json=body,
            headers={"Authorization": "Bearer " + key},
        )
        if r.is_error:
            raise HTTPException(r.status_code, "Gateway request failed")
        return r.json()
