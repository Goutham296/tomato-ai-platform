import os

from app.core import runtime


def order_providers(policy, model):
    names = [n for n, p in runtime.PROVIDERS.items() if p[0]]
    if policy == "fastest":
        names.sort(key=lambda n: runtime.latency[n])
    elif policy == "best quality":
        names.sort(key=lambda n: -float(os.getenv(n.upper() + "_QUALITY_SCORE", "0")))
    else:
        names.sort(key=lambda n: sum(runtime.PROVIDERS[n][3:]))
    names.sort(key=lambda n: runtime.PROVIDERS[n][2] != model and n != model)
    return names


async def upstream(body, n, chaos):
    if chaos == n:
        raise RuntimeError("chaos")
    p = runtime.PROVIDERS[n]
    payload = {**body, "model": p[2], "stream": False}
    payload.pop("stream_options", None)
    r = await runtime.app.state.client.post(
        p[1] + "/chat/completions",
        headers={"Authorization": "Bearer " + p[0]},
        json=payload,
    )
    r.raise_for_status()
    return r.json()
