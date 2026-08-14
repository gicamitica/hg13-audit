from __future__ import annotations

from .config import settings
from .control import trading_control
from .models import Position
from .runtime import PendingEntry, PendingExit, PumpBurstRuntime, TokenContext
from .sniper_runtime import SniperBurstRuntime
from .timeutil import monotonic_ms, now_utc


class FirstPriceScalpRuntime(SniperBurstRuntime):
    """PAPER experiment: buy at the first valid Pump price, then hold five seconds.

    Entry deliberately ignores momentum, acceleration, trade-rate, buy/sell ratio,
    net-flow and chase filters. If the Create event already provides a valid curve
    price, that is the entry signal. The first valid trade price is only a fallback
    when Create does not provide a usable price.

    The experiment has one fixed market hypothesis: measure the result exactly
    five seconds after first-price entry. A hard stop may exit earlier as emergency
    protection; otherwise there is no take-profit/trailing/momentum exit before the
    five-second horizon.
    """

    ENTRY_LATENCY_MS = 0
    SCALP_SECONDS = 5.0
    MAX_HOLD_SECONDS = SCALP_SECONDS
    NO_PRICE_GC_MS = 60_000

    @staticmethod
    def _entry_ready(ctx: TokenContext, now_mono: int) -> bool:
        pending = ctx.pending_entry
        return bool(
            pending is not None
            and ctx.position_id is None
            and not ctx.traded
            and now_mono >= pending.target_mono_ms
        )

    @classmethod
    def _fixed_exit_reason(cls, *, mark_return_pct: float, hold_seconds: float) -> str | None:
        if mark_return_pct <= -settings.hard_stop_pct:
            return f"hard stop {mark_return_pct:+.2f}%"
        if hold_seconds >= cls.SCALP_SECONDS:
            return f"fixed scalp {cls.SCALP_SECONDS:.1f}s"
        return None

    async def _queue_first_price_entry(self, ctx: TokenContext, *, reason: str) -> None:
        if ctx.position_id is not None or ctx.traded or ctx.pending_entry is not None:
            return
        if not trading_control.enabled:
            if ctx.view is not None:
                ctx.view.reason = "first price detected; trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            return
        if (
            ctx.last_price_sol <= 0
            or ctx.last_virtual_sol_reserves <= 0
            or ctx.last_virtual_token_reserves <= 0
        ):
            return

        now_mono = monotonic_ms()
        ctx.pending_entry = PendingEntry(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono,
            signal_price_sol=ctx.last_price_sol,
            signal_reason=reason,
        )
        if ctx.view is not None:
            ctx.view.reason = f"FIRST PRICE → BUY now | {reason}"
            self.state.upsert_launch(ctx.view)
        await self._execute_entry(ctx, now_mono)

    async def _on_create(self, event) -> None:
        # Keep the battle-tested Create decoding/context setup, but do not use its
        # momentum engine as an entry gate. The Create curve price is the first
        # executable PAPER price when reserves are valid.
        await super()._on_create(event)
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        # Prevent the telemetry BurstEngine from rejecting an unfilled context
        # while a transient oracle failure is being retried by the entry scheduler.
        ctx.engine.max_age_ms = self.NO_PRICE_GC_MS
        ctx.engine.min_samples = 1_000_000

        await self._queue_first_price_entry(ctx, reason="Pump Create curve price")

    async def _on_trade(self, event) -> None:
        # Bypass SniperBurstRuntime's momentum-gated _on_trade. The base method is
        # still useful for price/reserve bookkeeping and for monitoring an open
        # position. Our telemetry engine cannot SELECT because min_samples is huge.
        await PumpBurstRuntime._on_trade(self, event)

        ctx = self.contexts.get(event.mint)
        if ctx is None or ctx.position_id is not None or ctx.traded:
            return

        # Fallback only: if Create did not yield a valid price, the first valid
        # trade price becomes the entry price. No momentum qualification is used.
        await self._queue_first_price_entry(ctx, reason="first valid Pump trade price")

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        async with self._sniper_entry_lock:
            if ctx.pending_entry is None or ctx.position_id is not None or ctx.traded:
                return
            # Deliberately bypass SniperBurstRuntime's age/chase/momentum checks.
            await PumpBurstRuntime._execute_entry(self, ctx, now_mono)

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        if ctx.pending_exit is not None or ctx.exit_in_flight or ctx.last_price_sol <= 0:
            return
        try:
            sol_usd = await self._sniper_sol_usd_price()
        except Exception:
            return

        current_price_usd = ctx.last_price_sol * sol_usd
        hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
        mark_return_pct = ((current_price_usd / position.entry_fill_price) - 1) * 100
        reason = self._fixed_exit_reason(
            mark_return_pct=mark_return_pct,
            hold_seconds=hold_seconds,
        )
        if reason is None:
            return

        ctx.pending_exit = PendingExit(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono + self.EXIT_LATENCY_MS,
            reason=reason,
            signal_price_usd=current_price_usd,
            signal_return_pct=mark_return_pct,
        )

    async def _watchdog_context(self, ctx: TokenContext, now_mono: int) -> None:
        position = self._position(ctx)
        if position is not None:
            # Reuse the hardened position watchdog. MAX_HOLD_SECONDS is overridden
            # to the fixed five-second experiment horizon.
            await super()._watchdog_context(ctx, now_mono)
            return

        if ctx.traded:
            if ctx.position_id not in self.state.open_positions:
                await self.listener.untrack_mint(ctx.mint)
                self.contexts.pop(ctx.mint, None)
            return

        if ctx.pending_entry is not None and not trading_control.enabled:
            ctx.pending_entry = None
            if ctx.view is not None:
                ctx.view.reason = "BUY cancelled: trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            return

        # Technical garbage collection only: a token that never exposes any valid
        # price cannot be bought. This is not a market-quality filter.
        age_ms = max(0, now_mono - ctx.launch_mono_ms)
        if ctx.pending_entry is None and ctx.last_price_sol <= 0 and age_ms >= self.NO_PRICE_GC_MS:
            await self._reject_and_untrack(ctx, "no valid Pump price within 60s")
