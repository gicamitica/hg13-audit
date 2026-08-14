from __future__ import annotations

import asyncio

from .config import settings
from .control import trading_control
from .models import Decision, MomentumState
from .runtime import PendingExit, PumpBurstRuntime, TokenContext
from .timeutil import monotonic_ms, now_utc


class SniperBurstRuntime(PumpBurstRuntime):
    """Fast PAPER launch-sniper runtime.

    The base runtime still owns Pump launch/trade decoding, BurstEngine scoring,
    curve-impact PAPER fills and momentum exits. This subclass removes the old
    requirement for an additional market tick after a SELECT signal: once the
    configured PAPER latency has elapsed, the most recent still-valid SELECT can
    execute from a 50ms scheduler. Entry execution is serialized so a scheduler
    tick and a fresh Pump trade can never open the same token twice.

    The sniper watchdog also uses the BurstEngine deadline directly, so cleanup
    and entry eligibility cannot drift back to the old 15-second window.
    """

    WATCHDOG_INTERVAL_SECONDS = 0.05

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
    def _sniper_window_expired(ctx: TokenContext, now_mono: int) -> bool:
        age_ms = max(0, now_mono - ctx.launch_mono_ms)
        return age_ms >= ctx.engine.max_age_ms

    @staticmethod
    def _entry_ready(ctx: TokenContext, now_mono: int) -> bool:
        pending = ctx.pending_entry
        result = ctx.latest_momentum
        return bool(
            pending is not None
            and ctx.position_id is None
            and not ctx.traded
            and not SniperBurstRuntime._sniper_window_expired(ctx, now_mono)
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
            if self._sniper_window_expired(ctx, now_mono):
                ctx.pending_entry = None
                await self._reject_and_untrack(
                    ctx,
                    f"sniper window expired: no BUY after {ctx.engine.max_age_ms / 1000:.1f}s",
                )
                return
            await super()._execute_entry(ctx, now_mono)

    async def _sniper_entry_scheduler(self) -> None:
        try:
            while not self._stopping:
                await asyncio.sleep(self.WATCHDOG_INTERVAL_SECONDS)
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

    async def _watchdog(self) -> None:
        """Fast sniper cleanup and exit execution.

        Unlike the legacy 250ms/15s watchdog, this runs every 50ms and derives
        the entry deadline from each context's BurstEngine.max_age_ms (4s today).
        """
        try:
            while not self._stopping:
                await asyncio.sleep(self.WATCHDOG_INTERVAL_SECONDS)
                now_mono = monotonic_ms()
                for ctx in list(self.contexts.values()):
                    position = self._position(ctx)
                    if position is None:
                        if ctx.traded:
                            continue
                        if ctx.pending_entry is not None and not trading_control.enabled:
                            ctx.pending_entry = None
                            if ctx.view is not None:
                                ctx.view.reason = "BUY cancelled: trading is PAUSED"
                                self.state.upsert_launch(ctx.view)

                        if self._sniper_window_expired(ctx, now_mono):
                            ctx.pending_entry = None
                            await self._reject_and_untrack(
                                ctx,
                                f"sniper window expired: no qualified burst in first "
                                f"{ctx.engine.max_age_ms / 1000:.1f}s",
                            )
                        continue

                    if ctx.exit_in_flight:
                        continue
                    if ctx.pending_exit is not None:
                        if (
                            now_mono >= ctx.pending_exit.target_mono_ms
                            and ctx.last_virtual_sol_reserves > 0
                        ):
                            await self._execute_exit(ctx, now_mono)
                        continue

                    hold_seconds = max(
                        0.0, (now_utc() - position.opened_utc).total_seconds()
                    )
                    stale_seconds = max(
                        0.0, (now_mono - ctx.last_trade_mono_ms) / 1000
                    )
                    reason: str | None = None
                    if hold_seconds >= settings.max_hold_seconds:
                        reason = f"max hold {hold_seconds:.1f}s"
                    elif (
                        stale_seconds >= settings.stale_exit_seconds
                        and ctx.last_price_sol > 0
                    ):
                        reason = f"market without trade {stale_seconds:.1f}s"
                    if reason is not None:
                        ctx.pending_exit = PendingExit(
                            signal_mono_ms=now_mono,
                            target_mono_ms=now_mono + settings.default_latency_ms,
                            reason=reason,
                        )
        except asyncio.CancelledError:
            raise
