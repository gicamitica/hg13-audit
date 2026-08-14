from __future__ import annotations

from .config import settings
from .control import trading_control
from .curve import buy_price_impact_bps
from .exit_engine import ExitTracker
from .models import Decision, Position
from .oracle import sol_usd_oracle
from .runtime import PendingEntry, PendingExit, PumpBurstRuntime, TokenContext
from .sniper_runtime import SniperBurstRuntime
from .timeutil import monotonic_ms, now_utc


class FirstPriceScalpRuntime(SniperBurstRuntime):
    """PAPER experiment: buy every new Pump token at its first valid price.

    There are deliberately no market-quality entry filters here. Momentum,
    acceleration, move, trade-rate, buy/sell ratio, net-flow, confirmations and
    chase thresholds do not decide entry. A valid Create curve price is used
    immediately; the first valid trade price is only a fallback when Create does
    not expose a usable price.

    The experiment then holds the PAPER position for exactly five seconds. There
    is no take-profit, trailing exit, momentum exit, hard stop or stale-market exit
    before that horizon. This keeps the test interpretable: after collecting data,
    the scalp horizon itself can be increased or decreased without changing entry.
    """

    ENTRY_LATENCY_MS = 0
    EXIT_LATENCY_MS = 25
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
    def _fixed_exit_reason(cls, *, hold_seconds: float) -> str | None:
        if hold_seconds >= cls.SCALP_SECONDS:
            return f"fixed scalp {cls.SCALP_SECONDS:.1f}s"
        return None

    async def _queue_first_price_entry(self, ctx: TokenContext, *, reason: str) -> None:
        if ctx.position_id is not None or ctx.traded or ctx.pending_entry is not None:
            return
        if not trading_control.enabled:
            if ctx.view is not None:
                ctx.view.reason = "first price detected while trading is PAUSED"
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
            ctx.view.reason = f"FIRST PRICE -> BUY now | {reason}"
            self.state.upsert_launch(ctx.view)
        await self._execute_entry(ctx, now_mono)

    async def _on_create(self, event) -> None:
        # Reuse the low-latency processed Pump listener and battle-tested Create
        # decoding/context setup. Momentum remains telemetry only, never an entry gate.
        await super()._on_create(event)
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        ctx.engine.max_age_ms = self.NO_PRICE_GC_MS
        ctx.engine.min_samples = 1_000_000

        # Tokens that appeared while PAUSED are intentionally not bought later on
        # the next trade after START. Only launches observed while RUNNING are eligible.
        if not trading_control.enabled:
            if ctx.view is not None:
                ctx.view.reason = "launch observed while trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            await self.listener.untrack_mint(ctx.mint)
            self.contexts.pop(ctx.mint, None)
            return

        await self._queue_first_price_entry(ctx, reason="Pump Create curve price")

    async def _on_trade(self, event) -> None:
        # Bypass SniperBurstRuntime's momentum-gated trade callback. The base method
        # updates price/reserves and monitors an already-open position.
        await PumpBurstRuntime._on_trade(self, event)

        ctx = self.contexts.get(event.mint)
        if ctx is None or ctx.position_id is not None or ctx.traded:
            return

        # Fallback only: when Create had no usable price, the first valid trade price
        # becomes the entry signal. No momentum qualification is applied.
        await self._queue_first_price_entry(ctx, reason="first valid Pump trade price")

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        """Open PAPER directly from first price, without sniper market filters."""
        async with self._sniper_entry_lock:
            pending = ctx.pending_entry
            if pending is None or ctx.position_id is not None or ctx.traded:
                return
            if not trading_control.enabled:
                ctx.pending_entry = None
                return
            if (
                ctx.last_price_sol <= 0
                or ctx.last_virtual_sol_reserves <= 0
                or ctx.last_virtual_token_reserves <= 0
            ):
                return
            if self.state.available_cash_usd() + 1e-9 < settings.trade_size_usd:
                ctx.pending_entry = None
                await self._reject_and_untrack(ctx, "PAPER: insufficient cash for first-price BUY")
                return

            try:
                sol_usd = await sol_usd_oracle.price()
            except Exception as exc:
                self.state.set_feed_status(
                    "connected",
                    f"SOL/USD oracle: {type(exc).__name__}: {exc}",
                )
                return

            fixed_costs = settings.network_fee_usd + settings.priority_fee_usd
            traded_notional = (
                settings.trade_size_usd - fixed_costs
            ) / (1 + settings.protocol_fee_pct / 100)
            sol_input = traded_notional / sol_usd
            try:
                impact_bps = buy_price_impact_bps(
                    virtual_sol_reserves=ctx.last_virtual_sol_reserves,
                    virtual_token_reserves=ctx.last_virtual_token_reserves,
                    sol_input=sol_input,
                )
            except ValueError:
                ctx.pending_entry = None
                await self._reject_and_untrack(ctx, "PAPER: invalid curve state at first price")
                return

            # The measured curve impact is used as PAPER fill slippage, but it is not
            # an entry filter in this experiment.
            reference_price_usd = ctx.last_price_sol * sol_usd
            actual_latency = max(0, now_mono - pending.signal_mono_ms)
            position = self.executor.open_position(
                mint=ctx.mint,
                symbol=ctx.symbol,
                reference_price=reference_price_usd,
                wallet_budget_usd=settings.trade_size_usd,
                slippage_bps=impact_bps,
                latency_ms=actual_latency,
                metadata={
                    "entry_policy": "FIRST_PRICE",
                    "scalp_seconds": self.SCALP_SECONDS,
                    "signal_price_sol": pending.signal_price_sol,
                    "entry_price_sol": ctx.last_price_sol,
                    "entry_sol_usd": sol_usd,
                    "curve_impact_bps": impact_bps,
                    "signal_reason": pending.signal_reason,
                    "virtual_sol_reserves": ctx.last_virtual_sol_reserves,
                    "virtual_token_reserves": ctx.last_virtual_token_reserves,
                },
            )
            self.state.add_position(position)
            ctx.position_id = position.position_id
            ctx.traded = True
            ctx.pending_entry = None
            ctx.exit_tracker = ExitTracker(peak_price_usd=reference_price_usd)
            if ctx.view is not None:
                ctx.view.decision = Decision.SELECT
                ctx.view.reason = (
                    f"FIRST PRICE PAPER BUY ${settings.trade_size_usd:.2f} | "
                    f"latency {actual_latency}ms | curve impact {impact_bps:.1f} bps | "
                    f"fixed scalp {self.SCALP_SECONDS:.1f}s"
                )
                self.state.upsert_launch(ctx.view)

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        """No early market exit: only the fixed five-second horizon closes PAPER."""
        if ctx.pending_exit is not None or ctx.exit_in_flight:
            return
        hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
        reason = self._fixed_exit_reason(hold_seconds=hold_seconds)
        if reason is None:
            return

        current_price_usd = None
        signal_return_pct = None
        if ctx.last_price_sol > 0:
            try:
                sol_usd = await self._sniper_sol_usd_price()
                current_price_usd = ctx.last_price_sol * sol_usd
                if position.entry_fill_price > 0:
                    signal_return_pct = (
                        (current_price_usd / position.entry_fill_price) - 1
                    ) * 100
            except Exception:
                pass

        ctx.pending_exit = PendingExit(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono + self.EXIT_LATENCY_MS,
            reason=reason,
            signal_price_usd=current_price_usd,
            signal_return_pct=signal_return_pct,
        )

    async def _watchdog_context(self, ctx: TokenContext, now_mono: int) -> None:
        position = self._position(ctx)
        if position is not None:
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
            await self._evaluate_exit(ctx, position, now_mono)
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

        # Purely technical garbage collection. It does not score token quality.
        age_ms = max(0, now_mono - ctx.launch_mono_ms)
        if ctx.pending_entry is None and ctx.last_price_sol <= 0 and age_ms >= self.NO_PRICE_GC_MS:
            await self._reject_and_untrack(ctx, "no valid Pump price within 60s")
