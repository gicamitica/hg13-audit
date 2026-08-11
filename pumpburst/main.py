from __future__ import annotations

import asyncio

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .config import settings
from .control import trading_control
from .dashboard import DASHBOARD_HTML
from .demo import seed_demo
from .entry_guard import run_pending_entry_guard
from .runtime import PumpBurstRuntime
from .state import runtime_state
from .storage import SQLiteStore

app = FastAPI(title="PumpBurst", version="0.1.0")
pump_runtime = PumpBurstRuntime(runtime_state)
store: SQLiteStore | None = None
entry_guard_task: asyncio.Task | None = None


@app.on_event("startup")
async def startup() -> None:
    global store, entry_guard_task
    # Safety invariant: every process restart begins PAUSED.
    trading_control.stop()
    store = SQLiteStore(settings.db_path)
    runtime_state.attach_store(store)

    if settings.mode != "PAPER":
        runtime_state.set_feed_status("blocked", "LIVE executor is not implemented/enabled")
        return

    if settings.demo:
        runtime_state.set_feed_status("demo", None)
        if not runtime_state.launches:
            seed_demo(runtime_state)
        return

    if settings.market_feed_enabled:
        await pump_runtime.start()
        entry_guard_task = asyncio.create_task(
            run_pending_entry_guard(pump_runtime),
            name="pumpburst-entry-guard",
        )
    else:
        runtime_state.set_feed_status("disabled", None)


@app.on_event("shutdown")
async def shutdown() -> None:
    global entry_guard_task
    if entry_guard_task is not None:
        entry_guard_task.cancel()
        await asyncio.gather(entry_guard_task, return_exceptions=True)
        entry_guard_task = None
    if settings.mode == "PAPER" and not settings.demo and settings.market_feed_enabled:
        await pump_runtime.stop()
    if store is not None:
        store.close()


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return DASHBOARD_HTML


@app.get("/health")
async def health() -> dict:
    return {
        "ok": True,
        "mode": settings.mode,
        "timezone": settings.display_timezone,
        "market_feed_enabled": settings.market_feed_enabled,
        "feed_status": runtime_state.feed_status,
        "feed_error": runtime_state.feed_error,
        "trading": trading_control.as_json(),
        "live_execution_enabled": False,
    }


@app.get("/api/dashboard")
async def api_dashboard() -> dict:
    payload = runtime_state.dashboard()
    payload["trading"] = trading_control.as_json()
    return payload


@app.post("/api/control/start")
async def control_start() -> dict:
    if settings.mode != "PAPER":
        return {"ok": False, "error": "manual control is currently PAPER-only"}
    pump_runtime.resume_entries()
    return {"ok": True, "trading": trading_control.as_json()}


@app.post("/api/control/stop")
async def control_stop() -> dict:
    pump_runtime.pause_entries()
    return {"ok": True, "trading": trading_control.as_json()}


def run() -> None:
    uvicorn.run(
        "pumpburst.main:app",
        host=settings.ui_host,
        port=settings.ui_port,
        reload=False,
    )


if __name__ == "__main__":
    run()
