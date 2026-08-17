from __future__ import annotations

import os

from .control import trading_control
from .first_price_scalp_runtime import FirstPriceScalpRuntime
from .runtime import PendingEntry, TokenContext


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return default
    return max(0, value)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return max(0.1, value)


class RealisticScalpRuntime(FirstPriceScalpRuntime):
    """FirstPriceScalpRuntime with a simulation clock that actually advances.

    The strategy is untouched: same entry basis (final post-launch curve state),
    same fixed scalp horizon, no added filters, no added exits.

    The only change is temporal. The parent runtime sets target_mono_ms to the
    signal timestamp and then fills immediately, so the recorded latency is a
    variable subtracted from itself and can only ever be 0. That is lookahead:
    the fill uses the curve state observed at signal time, which is a state that
    had already passed by the time the PumpPortal websocket delivered it.

    Here the pending entry targets signal + ENTRY_LATENCY_MS, and the fill is
    taken from whatever curve state is observed at that later moment. Same for
    the exit. A fill also requires a price observation dated at or after the
    target: without one, LIVE would have had no confirmed executable price, so
    the entry is skipped rather than filled at a stale price.

    What this still does NOT model, and stays optimistic about:
      - competition for slot inclusion (assumes the fill always lands)
      - failed/reverted transactions and their sunk fees
      - priority fee and Jito tip escalation under contention
    """

    ENTRY_LATENCY_MS = _env_int("SIM_ENTRY_LATENCY_MS", 400)
    EXIT_LATENCY_MS = _env_int("SIM_EXIT_LATENCY_MS", 400)
    MAX_FILL_WAIT_MS = _env_int("SIM_MAX_FILL_WAIT_MS", 3_000)

    # Hold horizon. The parent hardcodes 5.0s; here it is tunable so the same
    # strategy can be measured at several horizons without touching the code.
    SCALP_SECONDS = _env_float("SIM_SCALP_SECONDS", 5.0)
    MAX_HOLD_SECONDS = SCALP_SECONDS

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # last_trade_mono_ms snapshot at signal time, per mint
        self._signal_trade_mono: dict[str, int] = {}

    async def _queue_first_price_entry(self, ctx: TokenContext, *, reason: str) -> None:
        """Queue the entry at signal + ENTRY_LATENCY_MS instead of filling now."""
        if ctx.position_id is not None or ctx.traded or ctx.pending_entry is not None:
            return
        if not trading_control.enabled:
            if ctx.view is not None:
                ctx.view.reason = "first executable price detected while trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            return
        if (
            ctx.last_price_sol <= 0
            or ctx.last_virtual_sol_reserves <= 0
            or ctx.last_virtual_token_reserves <= 0
        ):
            return

        now_mono = self._now_mono()
        ctx.pending_entry = PendingEntry(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono + self.ENTRY_LATENCY_MS,
            signal_price_sol=ctx.last_price_sol,
            signal_reason=reason,
        )
        self._signal_trade_mono[ctx.mint] = ctx.last_trade_mono_ms
        if ctx.view is not None:
            ctx.view.reason = (
                f"FIRST EXECUTABLE PRICE -> BUY queued +{self.ENTRY_LATENCY_MS}ms | {reason}"
            )
            self.state.upsert_launch(ctx.view)
        # Deliberately no immediate fill. The watchdog executes at the target.

    async def _evaluate_exit(self, ctx: TokenContext, position, now_mono: int) -> None:
        """Same exit decision, but the fill happens EXIT_LATENCY_MS later."""
        had_pending = ctx.pending_exit is not None
        await super()._evaluate_exit(ctx, position, now_mono)
        pending = ctx.pending_exit
        if pending is not None and not had_pending:
            pending.target_mono_ms = pending.signal_mono_ms + self.EXIT_LATENCY_MS

    async def _watchdog_context(self, ctx: TokenContext, now_mono: int) -> None:
        position = self._position(ctx)

        if position is None and ctx.pending_entry is not None and not ctx.traded:
            pending = ctx.pending_entry
            if not trading_control.enabled:
                ctx.pending_entry = None
                self._signal_trade_mono.pop(ctx.mint, None)
                if ctx.view is not None:
                    ctx.view.reason = "BUY cancelled: trading is PAUSED"
                    self.state.upsert_launch(ctx.view)
                return
            if now_mono < pending.target_mono_ms:
                return

            signal_snapshot = self._signal_trade_mono.get(ctx.mint, 0)
            executable = (
                ctx.last_trade_mono_ms >= pending.target_mono_ms
                and ctx.last_trade_mono_ms > signal_snapshot
                and ctx.last_price_sol > 0
                and ctx.last_virtual_sol_reserves > 0
                and ctx.last_virtual_token_reserves > 0
            )
            if not executable:
                if now_mono - pending.target_mono_ms < self.MAX_FILL_WAIT_MS:
                    return
                ctx.pending_entry = None
                self._signal_trade_mono.pop(ctx.mint, None)
                await self._reject_and_untrack(
                    ctx,
                    f"SIM SKIP: no executable price within {self.MAX_FILL_WAIT_MS}ms "
                    f"after +{self.ENTRY_LATENCY_MS}ms entry latency",
                )
                return

            self._signal_trade_mono.pop(ctx.mint, None)
            await self._execute_entry(ctx, now_mono)
            return

        if (
            position is not None
            and ctx.pending_exit is not None
            and not ctx.exit_in_flight
            and now_mono >= ctx.pending_exit.target_mono_ms
            and ctx.last_trade_mono_ms < ctx.pending_exit.target_mono_ms
        ):
            # No post-target observation yet. Wait, then mark the fill as stale so
            # these trades can be excluded from the analysis instead of silently
            # inflating results.
            if now_mono - ctx.pending_exit.target_mono_ms < self.MAX_FILL_WAIT_MS:
                return
            if "SIM_STALE_EXIT" not in ctx.pending_exit.reason:
                ctx.pending_exit.reason = f"{ctx.pending_exit.reason} | SIM_STALE_EXIT"

        await super()._watchdog_context(ctx, now_mono)

    @staticmethod
    def _now_mono() -> int:
        from .timeutil import monotonic_ms

        return monotonic_ms()
