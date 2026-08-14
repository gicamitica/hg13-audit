from __future__ import annotations

import asyncio
import logging

from .timeutil import monotonic_ms, now_utc

logger = logging.getLogger(__name__)


async def run_position_guard(runtime, *, interval_seconds: float = 0.10) -> None:
    """Self-heal and supervise durable PAPER positions.

    Open positions live in the durable RuntimeState/SQLite ledger, while the
    launch sniper keeps transient TokenContext objects in memory. If a context is
    ever lost or a watchdog task misses an exit, this independent supervisor
    reconstructs the context and re-runs the sniper watchdog path until the
    position is closed. It never opens positions and therefore remains active
    while entry trading is PAUSED.
    """
    try:
        while True:
            await asyncio.sleep(interval_seconds)
            now_mono = monotonic_ms()

            for position in list(runtime.state.open_positions.values()):
                ctx = runtime.contexts.get(position.mint)
                if ctx is None or ctx.position_id != position.position_id:
                    logger.error(
                        "position guard restoring orphan position id=%s mint=%s symbol=%s",
                        position.position_id,
                        position.mint,
                        position.symbol,
                    )
                    await runtime._restore_position(position)
                    ctx = runtime.contexts.get(position.mint)

                if ctx is None:
                    logger.error(
                        "position guard could not restore position id=%s mint=%s",
                        position.position_id,
                        position.mint,
                    )
                    continue

                try:
                    await runtime._watchdog_context(ctx, now_mono)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(
                        "position guard watchdog failure id=%s mint=%s symbol=%s",
                        position.position_id,
                        position.mint,
                        position.symbol,
                    )
                    continue

                # Surface overdue positions even if the underlying exit path
                # returns without raising. This prevents silent multi-minute
                # PAPER positions from going unnoticed again.
                if position.position_id in runtime.state.open_positions:
                    hold_seconds = max(
                        0.0,
                        (now_utc() - position.opened_utc).total_seconds(),
                    )
                    max_hold = float(getattr(runtime, "MAX_HOLD_SECONDS", 0.0) or 0.0)
                    if max_hold > 0 and hold_seconds >= max_hold + 1.0:
                        logger.error(
                            "position guard overdue id=%s mint=%s symbol=%s hold=%.2fs max=%.2fs pending_exit=%s reserves=%s/%s",
                            position.position_id,
                            position.mint,
                            position.symbol,
                            hold_seconds,
                            max_hold,
                            bool(ctx.pending_exit),
                            ctx.last_virtual_sol_reserves,
                            ctx.last_virtual_token_reserves,
                        )
    except asyncio.CancelledError:
        raise
