from __future__ import annotations

from collections.abc import Awaitable, Callable

from .config import settings
from .control import trading_control
from .curve import buy_price_impact_bps, sell_price_impact_bps
from .exit_engine import ExitTracker
from .models import Decision, Position
from .oracle import sol_usd_oracle
from .pumpfun import PumpCreateEvent, PumpLogsListener, PumpTradeEvent, decode_program_data_logs
from .runtime import PendingEntry, PendingExit, PumpBurstRuntime, TokenContext
from .sniper_runtime import SniperBurstRuntime, SniperPumpLogsListener
from .timeutil import monotonic_ms, now_utc

LaunchTransactionComplete = Callable[[str, tuple[str, ...]], Awaitable[None]]


class FirstPricePumpLogsListener(SniperPumpLogsListener):
    """Sniper listener that exposes the end of a launch transaction.

    A processed logs notification describes a transaction that has already
    executed. PAPER must therefore never fill between Create and bundled trades
    from that same transaction. We process every event in the notification first,
    then tell the runtime that the launch transaction is complete.
    """

    def __init__(
        self,
        *args,
        on_launch_transaction_complete: LaunchTransactionComplete,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._on_launch_transaction_complete = on_launch_transaction_complete

    async def _dispatch_notification(self, subscription_id: int, value: dict) -> None:
        if value.get("err") is not None:
            return
        signature = str(value.get("signature") or "")
        logs = value.get("logs") or []
        if not signature or not self._claim_signature(signature):
            return

        mint_scope = self._subscription_mints.get(subscription_id)
        if mint_scope is not None:
            # Call the base Pump listener directly: SniperPumpLogsListener would
            # claim the same signature a second time and intentionally drop it.
            await PumpLogsListener._dispatch_notification(self, subscription_id, value)
            return

        events = decode_program_data_logs(logs)
        if not events and self._looks_like_create(logs):
            events = await self._fetch_transaction_events(signature)
        if not events:
            return

        created_mints: list[str] = []

        # Create contexts first so every trade from the same transaction can update
        # the curve before PAPER entry becomes eligible.
        for event in events:
            if not isinstance(event, PumpCreateEvent) or not event.is_sol_paired:
                continue
            await self.track_mint(event.mint)
            await self.on_event(event)
            if event.mint not in created_mints:
                created_mints.append(event.mint)

        # Apply every trade in the transaction before signalling that its final
        # curve state is executable by a later transaction.
        for event in events:
            if isinstance(event, PumpTradeEvent) and event.mint in self._tracked_mints:
                await self.on_event(event)

        if created_mints:
            await self._on_launch_transaction_complete(signature, tuple(created_mints))


class FirstPriceScalpRuntime(SniperBurstRuntime):
    """PAPER experiment: first executable post-launch price, fixed five-second scalp.

    There are deliberately no market-quality entry filters. Momentum,
    acceleration, move, trade-rate, buy/sell ratio, net-flow, confirmations and
    chase thresholds do not decide entry.

    The entry basis is the final Pump bonding-curve state after the entire launch
    transaction has executed. This prevents PAPER from buying at the Create price
    before bundled/dev buys that were already part of that same transaction.

    The PAPER position then holds for five seconds. There is no take-profit,
    trailing exit, momentum exit, hard stop or stale-market exit before that
    horizon. SELL uses the SOL/USD snapshot captured at BUY so a network oracle
    refresh cannot stretch a five-second scalp into an eight-to-ten-second hold.
    """

    ENTRY_LATENCY_MS = 0
    EXIT_LATENCY_MS = 0
    SCALP_SECONDS = 5.0
    MAX_HOLD_SECONDS = SCALP_SECONDS
    NO_PRICE_GC_MS = 60_000

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._awaiting_launch_transaction: set[str] = set()
        self._seen_launch_mints: set[str] = set()
        self.listener = FirstPricePumpLogsListener(
            self.on_event,
            self.on_feed_status,
            on_launch_transaction_complete=self._on_launch_transaction_complete,
        )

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

    @staticmethod
    def _hold_seconds(position: Position, now_mono: int) -> float:
        opened_mono = (position.metadata or {}).get("opened_monotonic_ms")
        if isinstance(opened_mono, (int, float)) and 0 <= opened_mono <= now_mono:
            return max(0.0, (now_mono - float(opened_mono)) / 1000.0)
        return max(0.0, (now_utc() - position.opened_utc).total_seconds())

    @staticmethod
    def _position_sol_usd(position: Position) -> float:
        metadata = position.metadata or {}
        value = metadata.get("entry_sol_usd")
        if isinstance(value, (int, float)) and float(value) > 0:
            return float(value)
        entry_price_sol = metadata.get("entry_price_sol")
        if (
            isinstance(entry_price_sol, (int, float))
            and float(entry_price_sol) > 0
            and position.entry_reference_price > 0
        ):
            return position.entry_reference_price / float(entry_price_sol)
        return 0.0

    async def _queue_first_price_entry(self, ctx: TokenContext, *, reason: str) -> None:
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

        now_mono = monotonic_ms()
        ctx.pending_entry = PendingEntry(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono,
            signal_price_sol=ctx.last_price_sol,
            signal_reason=reason,
        )
        if ctx.view is not None:
            ctx.view.reason = f"FIRST EXECUTABLE PRICE -> BUY now | {reason}"
            self.state.upsert_launch(ctx.view)
        await self._execute_entry(ctx, now_mono)

    async def _on_create(self, event: PumpCreateEvent) -> None:
        # A mint is eligible only once. This is technical de-duplication, not a
        # market-quality filter.
        if event.mint in self._seen_launch_mints:
            if event.mint not in self.contexts:
                await self.listener.untrack_mint(event.mint)
            return
        self._seen_launch_mints.add(event.mint)

        # Reuse the low-latency processed Pump context setup. Momentum remains
        # telemetry only and never decides entry.
        await super()._on_create(event)
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        ctx.engine.max_age_ms = self.NO_PRICE_GC_MS
        ctx.engine.min_samples = 1_000_000

        # Tokens observed while PAUSED can never become stale backlog buys later.
        if not trading_control.enabled:
            if ctx.view is not None:
                ctx.view.reason = "launch observed while trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            await self.listener.untrack_mint(ctx.mint)
            self.contexts.pop(ctx.mint, None)
            return

        self._awaiting_launch_transaction.add(ctx.mint)
        if ctx.view is not None:
            ctx.view.reason = "launch transaction observed; waiting for final curve state"
            self.state.upsert_launch(ctx.view)

    async def _on_launch_transaction_complete(
        self,
        signature: str,
        created_mints: tuple[str, ...],
    ) -> None:
        for mint in created_mints:
            if mint not in self._awaiting_launch_transaction:
                continue
            self._awaiting_launch_transaction.discard(mint)
            ctx = self.contexts.get(mint)
            if ctx is None:
                continue

            if not trading_control.enabled:
                if ctx.view is not None:
                    ctx.view.reason = "launch transaction completed while trading is PAUSED"
                    self.state.upsert_launch(ctx.view)
                await self.listener.untrack_mint(ctx.mint)
                self.contexts.pop(ctx.mint, None)
                continue

            await self._queue_first_price_entry(
                ctx,
                reason=f"post-launch transaction final curve {signature[:12]}",
            )

    async def _on_trade(self, event: PumpTradeEvent) -> None:
        # Bypass SniperBurstRuntime's momentum-gated trade callback. The base method
        # updates the latest price/reserves and monitors an already-open position.
        await PumpBurstRuntime._on_trade(self, event)

        ctx = self.contexts.get(event.mint)
        if ctx is None or ctx.position_id is not None or ctx.traded:
            return

        # Trades bundled in the launch transaction update the final executable
        # curve state but are not allowed to trigger PAPER entry before that
        # transaction completes.
        if ctx.mint in self._awaiting_launch_transaction:
            return

        # Fallback: if the launch transaction had no usable price, the first later
        # valid Pump trade becomes the entry signal. No momentum filter is applied.
        await self._queue_first_price_entry(ctx, reason="first valid post-launch Pump trade price")

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        """Open PAPER directly from the first executable post-launch curve state."""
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

            # Curve impact is measured as PAPER fill slippage, never as an entry
            # quality filter in this experiment.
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
                    "entry_policy": "FIRST_EXECUTABLE_PRICE",
                    "entry_basis": "POST_LAUNCH_TRANSACTION_FINAL_CURVE",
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
                    f"FIRST EXECUTABLE PAPER BUY ${settings.trade_size_usd:.2f} | "
                    f"latency {actual_latency}ms | curve impact {impact_bps:.1f} bps | "
                    f"fixed scalp {self.SCALP_SECONDS:.1f}s"
                )
                self.state.upsert_launch(ctx.view)

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        """Schedule only the fixed five-second exit, without network I/O."""
        if ctx.pending_exit is not None or ctx.exit_in_flight:
            return
        hold_seconds = self._hold_seconds(position, now_mono)
        reason = self._fixed_exit_reason(hold_seconds=hold_seconds)
        if reason is None:
            return

        current_price_usd = None
        signal_return_pct = None
        sol_usd = self._position_sol_usd(position)
        if ctx.last_price_sol > 0 and sol_usd > 0:
            current_price_usd = ctx.last_price_sol * sol_usd
            if position.entry_fill_price > 0:
                signal_return_pct = (
                    (current_price_usd / position.entry_fill_price) - 1
                ) * 100

        ctx.pending_exit = PendingExit(
            signal_mono_ms=now_mono,
            target_mono_ms=now_mono,
            reason=reason,
            signal_price_usd=current_price_usd,
            signal_return_pct=signal_return_pct,
        )

    async def _execute_exit(self, ctx: TokenContext, now_mono: int) -> None:
        """Close PAPER from the 5s curve state without refreshing SOL/USD."""
        if ctx.exit_in_flight:
            return
        pending = ctx.pending_exit
        position = self._position(ctx)
        if pending is None or position is None or ctx.last_price_sol <= 0:
            return

        sol_usd = self._position_sol_usd(position)
        if sol_usd <= 0:
            return

        ctx.exit_in_flight = True
        try:
            try:
                impact_bps = sell_price_impact_bps(
                    virtual_sol_reserves=ctx.last_virtual_sol_reserves,
                    virtual_token_reserves=ctx.last_virtual_token_reserves,
                    token_input=position.quantity,
                )
            except ValueError:
                return

            reference_price_usd = ctx.last_price_sol * sol_usd
            actual_latency = max(0, now_mono - pending.signal_mono_ms)
            execution_return_pct = (
                (reference_price_usd / position.entry_fill_price) - 1
            ) * 100
            trade = self.executor.close_position(
                position=position,
                reference_price=reference_price_usd,
                exit_reason=pending.reason,
                slippage_bps=impact_bps,
                latency_ms=actual_latency,
                metadata={
                    "signal_price_usd": pending.signal_price_usd,
                    "signal_return_pct": pending.signal_return_pct,
                    "execution_return_pct_before_sell_impact": execution_return_pct,
                    "execution_price_sol": ctx.last_price_sol,
                    "execution_sol_usd": sol_usd,
                    "sol_usd_source": "entry_snapshot_fixed_5s",
                    "virtual_sol_reserves": ctx.last_virtual_sol_reserves,
                    "virtual_token_reserves": ctx.last_virtual_token_reserves,
                },
            )
            self.state.close_position(trade)
            ctx.position_id = None
            ctx.pending_exit = None
            if ctx.view is not None:
                ctx.view.reason = (
                    f"PAPER SELL {pending.reason} | P&L {trade.pnl_usd:+.2f} USD "
                    f"({trade.return_pct:+.2f}%)"
                )
                self.state.upsert_launch(ctx.view)
            await self.listener.untrack_mint(ctx.mint)
            self.contexts.pop(ctx.mint, None)
        finally:
            ctx.exit_in_flight = False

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
            if (
                ctx.pending_exit is not None
                and now_mono >= ctx.pending_exit.target_mono_ms
                and ctx.last_virtual_sol_reserves > 0
                and ctx.last_virtual_token_reserves > 0
            ):
                await self._execute_exit(ctx, now_mono)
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
