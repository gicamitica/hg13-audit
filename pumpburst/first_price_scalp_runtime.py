from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from .config import settings
from .control import trading_control
from .curve import buy_price_impact_bps, sell_price_impact_bps, spot_price_sol
from .exit_engine import ExitTracker
from .models import Decision, Position
from .momentum import MarketSample
from .oracle import sol_usd_oracle
from .pumpfun import PumpCreateEvent, PumpLogsListener, PumpTradeEvent, decode_program_data_logs
from .runtime import PendingEntry, PendingExit, TokenContext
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
    """PAPER experiment: first launch signal, current-curve fill, fixed 5s scalp.

    There are deliberately no market-quality entry filters. Momentum,
    acceleration, move, trade-rate, buy/sell ratio, net-flow, confirmations and
    chase thresholds do not decide entry.

    The signal becomes eligible only after the entire launch transaction has
    executed. PAPER then models one additional execution/inclusion interval while
    the feed remains live. The BUY fill uses the newest curve state observed at
    that execution moment rather than preserving the earlier launch price.

    The five-second hold starts from the simulated BUY fill. At +5.0s the SELL is
    filled from the newest observed curve state. No additional exit delay is added
    beyond the fixed five-second strategy horizon. No take-profit, trailing exit,
    momentum exit, hard stop or stale-market exit is active.
    """

    # BUY models one conservative Solana/Pump execution interval. This is not a
    # market filter; it models time between launch signal and a transaction landing.
    # The strategy itself remains BUY -> fixed 5.0s hold -> SELL, so exit fill does
    # not extend the holding period beyond that horizon.
    ENTRY_LATENCY_MS = 500
    EXIT_LATENCY_MS = 0
    SCALP_SECONDS = 5.0
    MAX_HOLD_SECONDS = SCALP_SECONDS
    NO_PRICE_GC_MS = 60_000
    ORACLE_MAX_CACHE_AGE_SECONDS = 60.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._awaiting_launch_transaction: set[str] = set()
        self._seen_launch_mints: set[str] = set()
        self._launch_signatures: dict[str, str] = {}
        self.listener = FirstPricePumpLogsListener(
            self.on_event,
            self.on_feed_status,
            on_launch_transaction_complete=self._on_launch_transaction_complete,
        )

    async def start(self) -> None:
        if self._tasks:
            return

        # Prime SOL/USD before launch processing starts. Entry execution itself
        # never performs oracle network I/O, so feed processing cannot freeze while
        # a launch is moving.
        try:
            await sol_usd_oracle.price()
        except Exception:
            pass

        await super().start()
        self._tasks.append(
            asyncio.create_task(
                self._refresh_sol_usd_cache(),
                name="pumpburst-sol-usd-cache",
            )
        )

    async def _refresh_sol_usd_cache(self) -> None:
        interval = max(0.5, min(2.0, settings.sol_usd_cache_seconds / 2))
        try:
            while not self._stopping:
                await asyncio.sleep(interval)
                try:
                    await sol_usd_oracle.price()
                except Exception:
                    # PAPER can continue using a recent cache snapshot. If there
                    # has never been a valid snapshot, pending entries remain
                    # technical-pending rather than inventing a conversion price.
                    pass
        except asyncio.CancelledError:
            raise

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

    @staticmethod
    def _price_drift_pct(signal_price_sol: float, execution_price_sol: float) -> float | None:
        if signal_price_sol <= 0 or execution_price_sol <= 0:
            return None
        return ((execution_price_sol / signal_price_sol) - 1) * 100

    def _update_trade_telemetry(self, ctx: TokenContext, result) -> None:
        """Update dashboard telemetry without allowing momentum to decide entry."""
        if ctx.view is None:
            return
        ctx.view.price_change_pct = result.price_change_pct
        ctx.view.trades_per_sec = result.trades_per_sec
        ctx.view.buy_sol_per_sec = result.buy_sol_per_sec
        ctx.view.sell_sol_per_sec = result.sell_sol_per_sec
        ctx.view.net_flow_sol_per_sec = result.net_flow_sol_per_sec
        ctx.view.price_velocity_pct_s = result.price_velocity_pct_s
        ctx.view.price_acceleration_pct_s2 = result.price_acceleration_pct_s2
        self.state.upsert_launch(ctx.view)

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
            target_mono_ms=now_mono + self.ENTRY_LATENCY_MS,
            signal_price_sol=ctx.last_price_sol,
            signal_reason=reason,
        )
        if ctx.view is not None:
            ctx.view.reason = (
                f"FIRST EXECUTABLE SIGNAL -> PAPER BUY pending {self.ENTRY_LATENCY_MS}ms | "
                f"{reason}"
            )
            self.state.upsert_launch(ctx.view)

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

            self._launch_signatures[mint] = signature
            await self._queue_first_price_entry(
                ctx,
                reason=f"post-launch transaction final curve {signature[:12]}",
            )

    async def _on_trade(self, event: PumpTradeEvent) -> None:
        """Apply Pump trade state without invoking legacy momentum entry logic."""
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        now_mono = monotonic_ms()
        ctx.last_trade_mono_ms = now_mono
        ctx.last_virtual_sol_reserves = event.virtual_sol_reserves
        ctx.last_virtual_token_reserves = event.virtual_token_reserves
        try:
            price_sol = spot_price_sol(
                event.virtual_sol_reserves,
                event.virtual_token_reserves,
            )
        except ValueError:
            return
        ctx.last_price_sol = price_sol

        ctx.trades_total += 1
        if event.is_buy:
            ctx.buy_sol_total += event.sol_amount_ui
        else:
            ctx.sell_sol_total += event.sol_amount_ui

        result = ctx.engine.add(
            MarketSample(
                elapsed_ms=max(0, now_mono - ctx.launch_mono_ms),
                price=price_sol,
                trades_total=ctx.trades_total,
                buy_sol_total=ctx.buy_sol_total,
                sell_sol_total=ctx.sell_sol_total,
            )
        )
        ctx.latest_momentum = result
        self._update_trade_telemetry(ctx, result)

        if ctx.pending_entry is not None and not trading_control.enabled:
            ctx.pending_entry = None
            if ctx.view is not None:
                ctx.view.reason = "BUY cancelled: trading is PAUSED"
                self.state.upsert_launch(ctx.view)
            return

        # If latency has elapsed, this very trade can become the current executable
        # curve state. No momentum/chase decision is consulted.
        if ctx.pending_entry is not None and self._entry_ready(ctx, now_mono):
            await self._execute_entry(ctx, now_mono)

        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        position = self._position(ctx)
        if position is not None:
            if ctx.pending_exit is not None and now_mono >= ctx.pending_exit.target_mono_ms:
                await self._execute_exit(ctx, now_mono)
                return
            await self._evaluate_exit(ctx, position, now_mono)
            return

        if ctx.traded or ctx.pending_entry is not None:
            return

        # Trades bundled in the launch transaction update the final executable
        # curve state but are not allowed to trigger PAPER entry before that
        # transaction completes.
        if ctx.mint in self._awaiting_launch_transaction:
            return

        # Fallback: if the launch transaction had no usable price, the first later
        # valid Pump trade becomes the entry signal. No momentum filter is applied.
        await self._queue_first_price_entry(
            ctx,
            reason="first valid post-launch Pump trade price",
        )

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        """Fill PAPER from the newest curve state after simulated execution delay."""
        async with self._sniper_entry_lock:
            pending = ctx.pending_entry
            if pending is None or ctx.position_id is not None or ctx.traded:
                return

            execution_mono = monotonic_ms()
            if execution_mono < pending.target_mono_ms:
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

            # Never wait on HTTP here. A network await on this critical path was
            # the source of stale launch-price fills in Holy Grail 1.3.
            sol_usd = sol_usd_oracle.cached_price(
                max_age_seconds=self.ORACLE_MAX_CACHE_AGE_SECONDS
            )
            if sol_usd is None:
                pending.target_mono_ms = execution_mono + 100
                if ctx.view is not None:
                    ctx.view.reason = "PAPER BUY technical-pending: SOL/USD cache not ready"
                    self.state.upsert_launch(ctx.view)
                return

            entry_price_sol = ctx.last_price_sol
            entry_virtual_sol = ctx.last_virtual_sol_reserves
            entry_virtual_token = ctx.last_virtual_token_reserves
            curve_state_age_ms = max(0, execution_mono - ctx.last_trade_mono_ms)

            fixed_costs = settings.network_fee_usd + settings.priority_fee_usd
            traded_notional = (
                settings.trade_size_usd - fixed_costs
            ) / (1 + settings.protocol_fee_pct / 100)
            sol_input = traded_notional / sol_usd
            try:
                impact_bps = buy_price_impact_bps(
                    virtual_sol_reserves=entry_virtual_sol,
                    virtual_token_reserves=entry_virtual_token,
                    sol_input=sol_input,
                )
            except ValueError:
                ctx.pending_entry = None
                await self._reject_and_untrack(ctx, "PAPER: invalid curve state at first-price fill")
                return

            # Curve impact is measured as PAPER fill slippage, never as an entry
            # quality filter in this experiment.
            reference_price_usd = entry_price_sol * sol_usd
            actual_latency = max(0, execution_mono - pending.signal_mono_ms)
            oracle_age = sol_usd_oracle.cache_age_seconds()
            launch_signature = self._launch_signatures.pop(ctx.mint, None)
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
                    "paper_fill_basis": "CURRENT_CURVE_AFTER_EXECUTION_LATENCY",
                    "scalp_seconds": self.SCALP_SECONDS,
                    "entry_latency_target_ms": self.ENTRY_LATENCY_MS,
                    "signal_price_sol": pending.signal_price_sol,
                    "entry_price_sol": entry_price_sol,
                    "entry_price_drift_pct": self._price_drift_pct(
                        pending.signal_price_sol,
                        entry_price_sol,
                    ),
                    "entry_curve_state_age_ms": curve_state_age_ms,
                    "entry_sol_usd": sol_usd,
                    "oracle_cache_age_ms": (
                        int(oracle_age * 1000) if oracle_age is not None else None
                    ),
                    "curve_impact_bps": impact_bps,
                    "signal_reason": pending.signal_reason,
                    "launch_signature": launch_signature,
                    "virtual_sol_reserves": entry_virtual_sol,
                    "virtual_token_reserves": entry_virtual_token,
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
                    f"REALISTIC PAPER BUY ${settings.trade_size_usd:.2f} | "
                    f"latency {actual_latency}ms | signal->fill "
                    f"{self._price_drift_pct(pending.signal_price_sol, entry_price_sol) or 0.0:+.2f}% | "
                    f"fixed scalp {self.SCALP_SECONDS:.1f}s"
                )
                self.state.upsert_launch(ctx.view)

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        """Fill SELL at the fixed +5s strategy horizon."""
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
        """Fill PAPER SELL from the newest curve state at the 5s horizon."""
        if ctx.exit_in_flight:
            return
        pending = ctx.pending_exit
        position = self._position(ctx)
        if pending is None or position is None or ctx.last_price_sol <= 0:
            return

        execution_mono = monotonic_ms()
        if execution_mono < pending.target_mono_ms:
            return

        sol_usd = self._position_sol_usd(position)
        if sol_usd <= 0:
            return

        ctx.exit_in_flight = True
        try:
            exit_price_sol = ctx.last_price_sol
            exit_virtual_sol = ctx.last_virtual_sol_reserves
            exit_virtual_token = ctx.last_virtual_token_reserves
            curve_state_age_ms = max(0, execution_mono - ctx.last_trade_mono_ms)

            try:
                impact_bps = sell_price_impact_bps(
                    virtual_sol_reserves=exit_virtual_sol,
                    virtual_token_reserves=exit_virtual_token,
                    token_input=position.quantity,
                )
            except ValueError:
                return

            reference_price_usd = exit_price_sol * sol_usd
            actual_latency = max(0, execution_mono - pending.signal_mono_ms)
            execution_return_pct = (
                (reference_price_usd / position.entry_fill_price) - 1
            ) * 100
            opened_mono = (position.metadata or {}).get("opened_monotonic_ms")
            actual_hold_ms = (
                max(0, int(execution_mono - opened_mono))
                if isinstance(opened_mono, (int, float))
                else None
            )
            trade = self.executor.close_position(
                position=position,
                reference_price=reference_price_usd,
                exit_reason=pending.reason,
                slippage_bps=impact_bps,
                latency_ms=actual_latency,
                metadata={
                    "paper_fill_basis": "CURRENT_CURVE_AT_FIXED_5S_HORIZON",
                    "exit_latency_target_ms": self.EXIT_LATENCY_MS,
                    "signal_price_usd": pending.signal_price_usd,
                    "signal_return_pct": pending.signal_return_pct,
                    "execution_return_pct_before_sell_impact": execution_return_pct,
                    "execution_price_sol": exit_price_sol,
                    "execution_sol_usd": sol_usd,
                    "sol_usd_source": "entry_snapshot_fixed_5s",
                    "exit_curve_state_age_ms": curve_state_age_ms,
                    "actual_hold_to_sell_fill_ms": actual_hold_ms,
                    "virtual_sol_reserves": exit_virtual_sol,
                    "virtual_token_reserves": exit_virtual_token,
                },
            )
            self.state.close_position(trade)
            ctx.position_id = None
            ctx.pending_exit = None
            if ctx.view is not None:
                ctx.view.reason = (
                    f"PAPER SELL {pending.reason} | hold {actual_hold_ms or 0}ms | "
                    f"P&L {trade.pnl_usd:+.2f} USD ({trade.return_pct:+.2f}%)"
                )
                self.state.upsert_launch(ctx.view)
            await self.listener.untrack_mint(ctx.mint)
            self.contexts.pop(ctx.mint, None)
        finally:
            ctx.exit_in_flight = False

    async def _reject_and_untrack(self, ctx: TokenContext, reason: str) -> None:
        self._launch_signatures.pop(ctx.mint, None)
        await super()._reject_and_untrack(ctx, reason)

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
