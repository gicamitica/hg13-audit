from __future__ import annotations

import asyncio

from .config import settings
from .timeutil import monotonic_ms


def pending_entry_expired(*, now_mono_ms: int, target_mono_ms: int) -> bool:
    return now_mono_ms >= target_mono_ms + settings.pending_entry_expire_ms


async def run_pending_entry_guard(runtime) -> None:
    """Expire SELECT->BUY intents that never receive a post-latency market tick.

    PAPER fills are intentionally based on the first observed market state after
    the configured latency. If no new Pump trade arrives soon enough, there is no
    defensible execution state, so the entry is rejected instead of hanging in
    the SELECT bucket forever.
    """
    try:
        while True:
            await asyncio.sleep(0.10)
            now_mono = monotonic_ms()
            for ctx in list(runtime.contexts.values()):
                pending = ctx.pending_entry
                if pending is None or ctx.position_id is not None:
                    continue
                if not pending_entry_expired(
                    now_mono_ms=now_mono,
                    target_mono_ms=pending.target_mono_ms,
                ):
                    continue
                if runtime.contexts.get(ctx.mint) is not ctx:
                    continue

                ctx.pending_entry = None
                await runtime._reject_and_untrack(
                    ctx,
                    "BUY expirat: niciun tick nou după fereastra de execuție",
                )
    except asyncio.CancelledError:
        raise
