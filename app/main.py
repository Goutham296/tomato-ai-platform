from pathlib import Path

from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.agents.refund import router as refund_router
from app.api.gateway import router as gateway_router
from app.api.metrics import router as metrics_router
from app.api.registry import router as registry_router
from app.api.teams import health
from app.api.teams import router as teams_router
from app.core.runtime import app

app.include_router(teams_router)
app.include_router(gateway_router)
app.include_router(metrics_router)
app.include_router(registry_router)
app.include_router(refund_router)

STATIC = Path(__file__).with_name("static")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", response_class=HTMLResponse)
async def home():
    state = await health()
    count = state["configured_providers"]
    label = f"Gateway {state['status']} · {count} configured provider{'s' if count != 1 else ''}"
    return HTMLResponse(
        INDEX.replace("{{gateway_status}}", label),
        headers={"Cache-Control": "no-store"},
    )
