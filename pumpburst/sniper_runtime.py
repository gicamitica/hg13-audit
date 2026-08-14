from __future__ import annotations

import asyncio
import json
import logging

from .config import settings
from .control import trading_control
from .models import Decision, MomentumState, Position
from .pumpfun import PumpLogsListener
from .runtime import PendingExit, PumpBurstRuntime, TokenContext
from .timeutil import monotonic_ms, now_utc

logger = logging.getLogger(__name__)


class SniperPumpLogsListener(PumpLogsListener):
    """Low-latency Pump listener used only by the PAPER launch sniper.

    Migration mode keeps the base listener's confirmed commitment. The launch
    sniper consumes processed logs so it can react to first-seconds Pump trades
    without waiting for confirmation. The HTTP transaction fallback in the base
    listener remains confirmed; normal Pump program-data events do not need it.
    """

    COMMITMENT = "processed"

    async def _send_subscribe(self, ws, pubkey: str, mint: str | None) -> None:
        request_id = self._new_id()
        self._pending_requests[request_id] = ("subscribe", mint)
        await ws.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "logsSubscribe",
                    "params": [{"mentions": [pubkey]}, {"commitment": self.COMMITMENT}],
                }
            )
        )


class SniperBurstRuntime(PumpBurstRuntime):
    """Fast PAPER launch-sniper runtime.

    This runtime is intentionally separate from migration mode. It uses a strict
    four-second entry window, processed Pump logs, a short exit scheduler and a
    scalp-oriented exit policy designed to bank an early move instead of holding
    through the first launch reversal.
    """

    WATCHDOG_INTERVAL_SECONDS = 0.01
    EXIT_LATENCY_MS = 25
    TAKE_PROFIT_PCT = 10.0
    TRAILING_ACTIVATION_PCT = 8.0
    TRAILING_DRAWDOWN_PCT = 2.5
    MAX_HOLD_SECONDS = 5.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Replace only this runtime's listener. Migration mode continues to use
        # PumpLogsListener with confirmed commitment.
        self.listener = SniperPumpLogsListener(self.on_event, self.on_feed_status)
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
    def _restored_curve_state(position: Position) -> tuple[int, int, float]:
        """Recover enough persisted curve state to unwind PAPER positions."""
        metadata = position.metadata or {}
        virtual_sol = int(
            metadata.get("last_virtual_sol_reserves")
            or metadata.get("virtual_sol_reserves")
            or 0
        )
        virtual_token = int(
            metadata.get("last_virtual_token_reserves")
            or metadata.get("virtual_token_reserves")
            or 0
        )
        price_sol = float(
            metadata.get("last_price_sol")
            or metadata.get("entry_price_sol")
            or 0.0
        )
        return virtual_sol, virtual_token, price_sol

    async def _restore_position(self, position: Position) -> None:
        await super()._restore_position(position)
        ctx = self.contexts.get(position.mint)
        if ctx is None:
            return
        virtual_sol, virtual_token, price_sol = self._restored_curve_state(position)
        ctx.last_virtual_sol_reserves = virtual_sol
        ctx.last_virtual_token_reserves = virtual_token
        if price_sol > 0:
            ctx.last_price_sol = price_sol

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

    @classmethod
    def _take_profit_reason(cls, entry_fill_price: float, current_price_usd: float) -> str | None:
        if entry_fill_price <= 0 or current_price_usd <= 0:
            return None
        mark_return_pct = ((current_price_usd / entry_fill_price) - 1) * 100
        if mark_return_pct >= cls.TAKE_PROFIT_PCT:
            return f"take profit {mark_return_pct:+.2f}%"
        return None

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        async with self._sniper_entry_lock:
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

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        """Scalp exit policy for LEGACY_BURST only.

        The old shared ExitEngine armed trailing at +3%, which is too close to
        breakeven for a $5 Pump trade after round-trip fees. This policy first
        banks +10%, trails only after +8%, preserves the configured hard stop and
        negative-momentum escape, and refuses to hold longer than five seconds.
        """
        if ctx.pending_exit is not None or ctx.exit_in_flight or ctx.last_price_sol <= 0:
            return
        try:
            sol_usd = await self._sniper_sol_usd_price()
        except Exception:
            return

        current_price_usd = ctx.last_price_sol * sol_usd
        hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
        tracker = ctx.exit_tracker
        if tracker is None:
            from .exit_engine import ExitTracker

            tracker = ExitTracker(peak_price_usd=max(position.entry_fill_price, current_price_usd))
            ctx.exit_tracker = tracker

        tracker.peak_price_usd = max(tracker.peak_price_usd, current_price_usd)
        entry = position.entry_fill_price
        mark_return_pct = ((current_price_usd / entry) - 1) * 100
        peak_gain_pct = ((tracker.peak_price_usd / entry) - 1) * 100
        drawdown_from_peak_pct = ((current_price_usd / tracker.peak_price_usd) - 1) * 100

        reason = self._take_profit_reason(entry, current_price_usd)
        if reason is None and mark_return_pct <= -settings.hard_stop_pct:
            reason = f"hard stop {mark_return_pct:+.2f}%"
        if (
            reason is None
            and peak_gain_pct >= self.TRAILING_ACTIVATION_PCT
            and drawdown_from_peak_pct <= -self.TRAILING_DRAWDOWN_PCT
        ):
            reason = (
                f"sniper trailing: peak {peak_gain_pct:+.2f}%, "
                f"drawdown {drawdown_from_peak_pct:.2f}%"
            )

        negative = False
        momentum = ctx.latest_momentum
        if momentum is not None:
            negative = (
                momentum.state is MomentumState.REVERSAL
                or (
                    momentum.price_velocity_pct_s < 0
                    and momentum.net_flow_sol_per_sec < 0
                )
            )
        tracker.negative_confirmations = tracker.negative_confirmations + 1 if negative else 0
        if reason is None and tracker.negative_confirmations >= settings.negative_momentum_confirmations:
            reason = f"momentum reversal x{tracker.negative_confirmations}"

        if reason is None and hold_seconds >= self.MAX_HOLD_SECONDS:
            reason = f"max hold {hold_seconds:.1f}s"

        if reason is not None:
            ctx.pending_exit = PendingExit(
                signal_mono_ms=now_mono,
                target_mono_ms=now_mono + self.EXIT_LATENCY_MS,
                reason=reason,
                signal_price_usd=current_price_usd,
                signal_return_pct=mark_return_pct,
            )

    async def _sniper_sol_usd_price(self) -> float:
        # Kept behind a tiny method so exit timing can be tested/mocked without
        # changing the shared oracle implementation.
        from .oracle import sol_usd_oracle

        return await sol_usd_oracle.price()

    async def _watchdog_context(self, ctx: TokenContext, now_mono: int) -> None:
        position = self._position(ctx)
        if position is None:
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

            if self._sniper_window_expired(ctx, now_mono):
                ctx.pending_entry = None
                await self._reject_and_untrack(
                    ctx,
                    f"sniper window expired: no qualified burst in first "
                    f"{ctx.engine.max_age_ms / 1000:.1f}s",
                )
            return

        if ctx.exit_in_flight:
            return
        if ctx.pending_exit is not None:
            if (
                now_mono >= ctx.pending_exit.target_mono_ms
                and ctx.last_virtual_sol_reserves > 0
                and ctx.last_virtual_token_reserves > 0
            ):
                await self._execute_exit(ctx, now_mono)
            return

        hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
        stale_seconds = max(0.0, (now_mono - ctx.last_trade_mono_ms) / 1000)
        reason: str | None = None
        if hold_seconds >= self.MAX_HOLD_SECONDS:
            reason = f"max hold {hold_seconds:.1f}s"
        elif stale_seconds >= settings.stale_exit_seconds and ctx.last_price_sol > 0:
            reason = f"market without trade {stale_seconds:.1f}s"
        if reason is not None:
            signal_return_pct = None
            if position.entry_fill_price > 0 and ctx.last_price_sol > 0:
                try:
                    sol_usd = await self._sniper_sol_usd_price()
                    current_price_usd = ctx.last_price_sol * sol_usd
                    signal_return_pct = ((current_price_usd / position.entry_fill_price) - 1) * 100
                except Exception:
                    current_price_usd = None
            else:
                current_price_usd = None
            ctx.pending_exit = PendingExit(
                signal_mono_ms=now_mono,
                target_mono_ms=now_mono + self.EXIT_LATENCY_MS,
                reason=reason,
                signal_price_usd=current_price_usd,
                signal_return_pct=signal_return_pct,
            )

    async def _watchdog(self) -> None:
        """10ms sniper cleanup and exit execution with per-token isolation."""
        try:
            while not self._stopping:
                await asyncio.sleep(self.WATCHDOG_INTERVAL_SECONDS)
                now_mono = monotonic_ms()
                for ctx in list(self.contexts.values()):
                    try:
                        await self._watchdog_context(ctx, now_mono)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception(
                            "sniper watchdog context failed mint=%s symbol=%s",
                            ctx.mint,
                            ctx.symbol,
                        )
        except asyncio.CancelledError:
            raise
