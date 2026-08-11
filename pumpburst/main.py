from __future__ import annotations

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .config import settings
from .dashboard import DASHBOARD_HTML
from .demo import seed_demo
from .state import runtime_state

app = FastAPI(title="PumpBurst", version="0.1.0")


@app.on_event("startup")
def startup() -> None:
    if settings.demo and not runtime_state.launches:
        seed_demo(runtime_state)


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return DASHBOARD_HTML


@app.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "mode": settings.mode,
        "timezone": settings.display_timezone,
        "live_execution_enabled": False,
    }


@app.get("/api/dashboard")
def api_dashboard() -> dict:
    return runtime_state.dashboard()


def run() -> None:
    uvicorn.run(
        "pumpburst.main:app",
        host=settings.ui_host,
        port=settings.ui_port,
        reload=False,
    )


if __name__ == "__main__":
    run()
