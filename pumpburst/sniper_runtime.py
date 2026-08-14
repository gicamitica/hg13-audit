from __future__ import annotations

import asyncio

from .control import trading_control
from .models import Decision, MomentumState
from .runtime import PumpBurstRuntime, TokenContext
from .timeutil import monotonic_ms


class SniperBurstRuntime(PumpBurstRuntime):
    """Fast PAPER launch-sniper runtime.

    The base runtime still owns Pump launch/trade decoding, BurstEngine scoring,
    curve-impact PAPER fills and momentum exits. This subclass removes the old
    requirement for an additional market tick after a SELECT signal: once the
    configured PAPER latency has elapsed, the most recent still-valid SELECT can
    execute from a 50ms scheduler. Entry execution is serialized so a scheduler
    tick and a fresh Pump trade can never open the same token twice.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._sniper_entry_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._tasks:
            return
        await super().start()
        self._tasks.append(
            asyncio.create_task(
                self._sniper_entry_scheduler(),
                name="pumpburst-sniper-entry",
            )
        )

    @staticmethod
    def _entry_ready(ctx: TokenContext, now_mono: int) -> bool:
        pending = ctx.pending_entry
        result = ctx.latest_momentum
        return bool(
            pending is not None
            and ctx.position_id is None
            and not ctx.traded
            and now_mono >= pending.target_mono_ms
            and result is not None
            and result.decision is Decision.SELECT
            and result.state is not MomentumState.REVERSAL
        )

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        async with self._sniper_entry_lock:
            # Another trade/scheduler tick may have completed the entry while we
            # were waiting for the lock.
            if ctx.pending_entry is None or ctx.position_id is not None or ctx.traded:
                return
            await super()._execute_entry(ctx, now_mono)

    async def _sniper_entry_scheduler(self) -> None:
        try:
            while not self._stopping:
                await asyncio.sleep(0.05)
                if not trading_control.enabled:
                    continue
                now_mono = monotonic_ms()
                for ctx in list(self.contexts.values()):
                    if not self._entry_ready(ctx, now_mono):
                        continue
                    if self.contexts.get(ctx.mint) is not ctx:
                        continue
                    await self._execute_entry(ctx, now_mono)
        except asyncio.CancelledError:
            raise
