from __future__ import annotations

import asyncio

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from .config import settings
from .control import trading_control
from .dashboard_en import DASHBOARD_HTML_EN
from .demo import seed_demo
from .entry_guard import run_pending_entry_guard
from .first_price_scalp_runtime import FirstPriceScalpRuntime
from .hardened_migration_runtime import HardenedMigrationRuntime
from .localization import localize_payload, to_english_text
from .position_guard import run_position_guard
from .state import runtime_state
from .storage import SQLiteStore
from .token_icons import token_icon_resolver

app = FastAPI(title="PumpBurst", version="0.4.0")
pump_runtime = (
    HardenedMigrationRuntime(runtime_state)
    if settings.strategy == "TRANSCRIPT_MIGRATION"
    else FirstPriceScalpRuntime(runtime_state)
)
store: SQLiteStore | None = None
entry_guard_task: asyncio.Task | None = None
position_guard_task: asyncio.Task | None = None


def _add_icon_urls(payload: dict) -> None:
    """Attach same-origin display URLs without touching trading state."""
    for key in ("new", "selected", "rejected", "open_positions", "closed_trades"):
        rows = payload.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            mint = str(row.get("mint") or "").strip()
            if mint:
                row["icon_url"] = f"/api/token-icon/{mint}"


def _runtime_policy() -> dict:
    if isinstance(pump_runtime, FirstPriceScalpRuntime):
        return {
            "runtime": "FIRST_PRICE_SCALP",
            "entry_policy": "FIRST_VALID_PRICE",
            "entry_basis": "POST_LAUNCH_TRANSACTION_FINAL_CURVE",
            "entry_guard_enabled": False,
            "scalp_seconds": pump_runtime.SCALP_SECONDS,
            "entry_market_filters": False,
            "early_exit_filters": False,
            "fixed_scalp_enabled": True,
        }
    return {
        "runtime": type(pump_runtime).__name__,
        "entry_policy": settings.strategy,
        "entry_basis": None,
        "entry_guard_enabled": settings.strategy == "LEGACY_BURST",
        "scalp_seconds": None,
        "entry_market_filters": True,
        "early_exit_filters": True,
        "fixed_scalp_enabled": False,
    }


def _active_guard_flags() -> dict:
    """Expose guards that are actually active in the selected runtime.

    FIRST_PRICE_SCALP intentionally bypasses the migration holder/exit guards.
    Keeping their configured values in health/dashboard would incorrectly suggest
    that they can block first-price entry or close a position before the fixed 5s.
    """
    if isinstance(pump_runtime, FirstPriceScalpRuntime):
        return {
            "holder_guard_enabled": False,
            "exit_guard_enabled": False,
        }
    return {
        "holder_guard_enabled": settings.holder_guard_enabled,
        "exit_guard_enabled": settings.exit_guard_enabled,
    }


@app.on_event("startup")
async def startup() -> None:
    global store, entry_guard_task, position_guard_task
    # Every process restart begins PAUSED; feeds/exits may still stay online.
    trading_control.stop()
    store = SQLiteStore(settings.db_path)
    runtime_state.attach_store(store)

    if settings.mode != "PAPER":
        runtime_state.set_feed_status("blocked", "LIVE execution remains disabled")
        return

    if settings.demo:
        runtime_state.set_feed_status("demo", None)
        if not runtime_state.launches:
            seed_demo(runtime_state)
        return

    if settings.market_feed_enabled:
        await pump_runtime.start()
        if settings.strategy == "LEGACY_BURST":
            # FIRST_PRICE_SCALP executes immediately from the first defensible
            # post-launch curve state. The old pending-entry expiry guard belonged
            # to the momentum strategy and must not cancel these entries.
            if not isinstance(pump_runtime, FirstPriceScalpRuntime):
                entry_guard_task = asyncio.create_task(
                    run_pending_entry_guard(pump_runtime),
                    name="pumpburst-entry-guard",
                )
            position_guard_task = asyncio.create_task(
                run_position_guard(pump_runtime),
                name="pumpburst-position-guard",
            )
    else:
        runtime_state.set_feed_status("disabled", None)


@app.on_event("shutdown")
async def shutdown() -> None:
    global entry_guard_task, position_guard_task
    for task in (entry_guard_task, position_guard_task):
        if task is not None:
            task.cancel()
    await asyncio.gather(
        *(task for task in (entry_guard_task, position_guard_task) if task is not None),
        return_exceptions=True,
    )
    entry_guard_task = None
    position_guard_task = None
    if settings.mode == "PAPER" and not settings.demo and settings.market_feed_enabled:
        await pump_runtime.stop()
    await token_icon_resolver.close()
    if store is not None:
        store.close()


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return DASHBOARD_HTML_EN


@app.get("/health")
async def health() -> dict:
    return {
        "ok": True,
        "mode": settings.mode,
        "strategy": settings.strategy,
        "launchpad": settings.launchpad,
        "timezone": settings.display_timezone,
        "market_feed_enabled": settings.market_feed_enabled,
        "feed_status": runtime_state.feed_status,
        "feed_error": to_english_text(runtime_state.feed_error),
        "trading": trading_control.as_json(),
        **_active_guard_flags(),
        "live_execution_enabled": False,
        **_runtime_policy(),
    }


@app.get("/api/dashboard")
async def api_dashboard() -> dict:
    payload = runtime_state.dashboard()
    _add_icon_urls(payload)
    payload["trading"] = trading_control.as_json()
    payload.update(_active_guard_flags())
    payload.update(_runtime_policy())
    return localize_payload(payload)


@app.get("/api/token-icon/{mint}")
async def token_icon(mint: str):
    """Resolve a token logo for display only; failures fall back in the UI."""
    try:
        icon_url = await token_icon_resolver.resolve(mint)
    except Exception:
        icon_url = None
    if not icon_url:
        raise HTTPException(status_code=404, detail="token icon unavailable")
    return RedirectResponse(url=icon_url, status_code=307)


@app.post("/api/control/start")
async def control_start() -> dict:
    if settings.mode != "PAPER":
        return {"ok": False, "error": "manual control is currently PAPER-only"}
    pump_runtime.resume_entries()
    runtime_state.reset_trading_session(started_utc=trading_control.started_utc)
    return {"ok": True, "trading": trading_control.as_json()}


@app.post("/api/control/stop")
async def control_stop() -> dict:
    pump_runtime.pause_entries()
    runtime_state.end_trading_session()
    return {"ok": True, "trading": trading_control.as_json()}


@app.post("/api/positions/{position_id}/sell")
async def manual_sell(position_id: str) -> dict:
    if settings.strategy != "TRANSCRIPT_MIGRATION":
        raise HTTPException(
            status_code=400,
            detail="manual transcript SELL unavailable in legacy mode",
        )
    try:
        trade = await pump_runtime.manual_sell(position_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"SELL PAPER: {type(exc).__name__}: {exc}") from exc
    return {"ok": True, "trade": localize_payload(trade)}


def run() -> None:
    uvicorn.run(
        "pumpburst.main:app",
        host=settings.ui_host,
        port=settings.ui_port,
        reload=False,
    )


if __name__ == "__main__":
    run()
