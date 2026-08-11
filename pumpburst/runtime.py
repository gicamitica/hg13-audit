from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import settings
from .control import trading_control
from .curve import buy_price_impact_bps, sell_price_impact_bps, spot_price_sol
from .execution.paper import PaperExecutor
from .exit_engine import ExitEngine, ExitTracker
from .models import Decision, LaunchView, MomentumState, Position
from .momentum import BurstEngine, MarketSample, MomentumResult
from .oracle import sol_usd_oracle
from .pumpfun import PumpCreateEvent, PumpEvent, PumpLogsListener, PumpTradeEvent
from .state import RuntimeState
from .timeutil import monotonic_ms, now_utc, to_local

UTC = timezone.utc


@dataclass(slots=True)
class PendingEntry:
    signal_mono_ms: int
    target_mono_ms: int
    signal_price_sol: float
    signal_reason: str


@dataclass(slots=True)
class PendingExit:
    signal_mono_ms: int
    target_mono_ms: int
    reason: str
    signal_price_usd: float | None = None
    signal_return_pct: float | None = None


@dataclass(slots=True)
class TokenContext:
    mint: str
    symbol: str
    name: str
    launch_utc: datetime
    launch_mono_ms: int
    engine: BurstEngine = field(default_factory=BurstEngine)
    view: LaunchView | None = None
    trades_total: int = 0
    buy_sol_total: float = 0.0
    sell_sol_total: float = 0.0
    last_trade_mono_ms: int = 0
    last_price_sol: float = 0.0
    last_virtual_sol_reserves: int = 0
    last_virtual_token_reserves: int = 0
    latest_momentum: MomentumResult | None = None
    pending_entry: PendingEntry | None = None
    pending_exit: PendingExit | None = None
    position_id: str | None = None
    traded: bool = False
    exit_tracker: ExitTracker | None = None
    exit_in_flight: bool = False


class PumpBurstRuntime:
    def __init__(self, state: RuntimeState) -> None:
        self.state = state
        self.executor = PaperExecutor()
        self.exit_engine = ExitEngine()
        self.listener = PumpLogsListener(self.on_event, self.on_feed_status)
        self.contexts: dict[str, TokenContext] = {}
        self._tasks: list[asyncio.Task] = []
        self._stopping = False

    def on_feed_status(self, status: str, error: str | None) -> None:
        self.state.set_feed_status(status, error)

    async def start(self) -> None:
        if self._tasks:
            return
        self._stopping = False
        self.state.set_feed_status("starting", None)
        self._tasks = [
            asyncio.create_task(self.listener.run(), name="pumpburst-pump-listener"),
            asyncio.create_task(self._watchdog(), name="pumpburst-watchdog"),
        ]
        for position in list(self.state.open_positions.values()):
            await self._restore_position(position)

    async def stop(self) -> None:
        self._stopping = True
        await self.listener.stop()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def pause_entries(self) -> None:
        trading_control.stop()
        for ctx in self.contexts.values():
            if ctx.position_id is not None:
                continue
            if ctx.pending_entry is not None:
                ctx.pending_entry = None
            if ctx.view is not None and ctx.view.decision is Decision.SELECT:
                ctx.view.reason = "SELECT detectat, dar trading-ul este PAUSED"
                self.state.upsert_launch(ctx.view)

    def resume_entries(self) -> None:
        trading_control.start()

    async def _restore_position(self, position: Position) -> None:
        now_mono = monotonic_ms()
        entry_price_sol = float(position.metadata.get("entry_price_sol", 0.0) or 0.0)
        ctx = TokenContext(
            mint=position.mint,
            symbol=position.symbol,
            name=position.symbol,
            launch_utc=position.opened_utc,
            launch_mono_ms=now_mono,
            last_trade_mono_ms=now_mono,
            last_price_sol=entry_price_sol,
            position_id=position.position_id,
            traded=True,
            exit_tracker=ExitTracker(peak_price_usd=position.entry_fill_price),
        )
        self.contexts[position.mint] = ctx
        await self.listener.track_mint(position.mint)

    @staticmethod
    def _event_time(timestamp: int) -> datetime:
        now = now_utc()
        try:
            event_time = datetime.fromtimestamp(timestamp, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return now
        if abs((now - event_time).total_seconds()) > 600:
            return now
        return event_time

    async def on_event(self, event: PumpEvent) -> None:
        self.state.note_feed_event()
        if isinstance(event, PumpCreateEvent):
            await self._on_create(event)
        elif isinstance(event, PumpTradeEvent):
            await self._on_trade(event)

    async def _on_create(self, event: PumpCreateEvent) -> None:
        if event.mint in self.contexts:
            return
        launch_utc = self._event_time(event.timestamp)
        launch_mono = monotonic_ms()
        try:
            initial_price_sol = spot_price_sol(event.virtual_sol_reserves, event.virtual_token_reserves)
        except ValueError:
            initial_price_sol = 0.0

        ctx = TokenContext(
            mint=event.mint,
            symbol=event.symbol.strip() or event.mint[:6],
            name=event.name.strip() or event.symbol.strip() or event.mint[:8],
            launch_utc=launch_utc,
            launch_mono_ms=launch_mono,
            last_trade_mono_ms=launch_mono,
            last_price_sol=initial_price_sol,
            last_virtual_sol_reserves=event.virtual_sol_reserves,
            last_virtual_token_reserves=event.virtual_token_reserves,
        )
        if initial_price_sol > 0:
            ctx.engine.add(
                MarketSample(
                    elapsed_ms=0,
                    price=initial_price_sol,
                    trades_total=0,
                    buy_sol_total=0.0,
                    sell_sol_total=0.0,
                )
            )
        ctx.view = LaunchView(
            mint=ctx.mint,
            symbol=ctx.symbol,
            name=ctx.name,
            launch_utc=launch_utc,
            launch_local=to_local(launch_utc),
            decision=Decision.WATCH,
            reason="launch detectat; colectez primele tranzacții",
        )
        self.contexts[event.mint] = ctx
        self.state.upsert_launch(ctx.view)

    def _position(self, ctx: TokenContext) -> Position | None:
        if ctx.position_id is None:
            return None
        return self.state.open_positions.get(ctx.position_id)

    async def _on_trade(self, event: PumpTradeEvent) -> None:
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        now_mono = monotonic_ms()
        ctx.last_trade_mono_ms = now_mono
        ctx.last_virtual_sol_reserves = event.virtual_sol_reserves
        ctx.last_virtual_token_reserves = event.virtual_token_reserves
        try:
            price_sol = spot_price_sol(event.virtual_sol_reserves, event.virtual_token_reserves)
        except ValueError:
            return
        ctx.last_price_sol = price_sol

        ctx.trades_total += 1
        if event.is_buy:
            ctx.buy_sol_total += event.sol_amount_ui
        else:
            ctx.sell_sol_total += event.sol_amount_ui
        elapsed_ms = max(0, now_mono - ctx.launch_mono_ms)
        result = ctx.engine.add(
            MarketSample(
                elapsed_ms=elapsed_ms,
                price=price_sol,
                trades_total=ctx.trades_total,
                buy_sol_total=ctx.buy_sol_total,
                sell_sol_total=ctx.sell_sol_total,
            )
        )
        ctx.latest_momentum = result
        self._update_view(ctx, result)

        if ctx.pending_entry is not None and not trading_control.enabled:
            ctx.pending_entry = None
            if ctx.view is not None:
                ctx.view.reason = "BUY anulat: trading-ul este PAUSED"
                self.state.upsert_launch(ctx.view)

        if ctx.pending_entry is not None and now_mono >= ctx.pending_entry.target_mono_ms:
            # The burst must still be fully qualified at execution time. A WATCH
            # here means buyer dominance/acceleration weakened during latency.
            if result.decision is not Decision.SELECT or result.state is MomentumState.REVERSAL:
                ctx.pending_entry = None
                if ctx.view is not None:
                    ctx.view.reason = "BUY anulat în latență: burst-ul nu mai este confirmat"
                    self.state.upsert_launch(ctx.view)
            else:
                await self._execute_entry(ctx, now_mono)

        position = self._position(ctx)
        if position is not None:
            if ctx.pending_exit is not None and now_mono >= ctx.pending_exit.target_mono_ms:
                await self._execute_exit(ctx, now_mono)
                return
            await self._evaluate_exit(ctx, position, now_mono)
            return

        if not ctx.traded and ctx.pending_entry is None and result.decision is Decision.SELECT:
            if not trading_control.enabled:
                if ctx.view is not None:
                    ctx.view.reason = f"SELECT detectat, trading PAUSED | {result.reason}"
                    self.state.upsert_launch(ctx.view)
                return
            ctx.pending_entry = PendingEntry(
                signal_mono_ms=now_mono,
                target_mono_ms=now_mono + settings.default_latency_ms,
                signal_price_sol=price_sol,
                signal_reason=result.reason,
            )
            if ctx.view is not None:
                ctx.view.reason = f"SELECT → BUY pending {settings.default_latency_ms}ms | {result.reason}"
                self.state.upsert_launch(ctx.view)
            return

        if not ctx.traded and ctx.pending_entry is None and result.decision is Decision.REJECT:
            await self._reject_and_untrack(ctx, result.reason)

    def _update_view(self, ctx: TokenContext, result: MomentumResult) -> None:
        if ctx.view is None:
            return
        ctx.view.price_change_pct = result.price_change_pct
        ctx.view.trades_per_sec = result.trades_per_sec
        ctx.view.buy_sol_per_sec = result.buy_sol_per_sec
        ctx.view.sell_sol_per_sec = result.sell_sol_per_sec
        ctx.view.net_flow_sol_per_sec = result.net_flow_sol_per_sec
        ctx.view.price_velocity_pct_s = result.price_velocity_pct_s
        ctx.view.price_acceleration_pct_s2 = result.price_acceleration_pct_s2
        ctx.view.decision = result.decision
        ctx.view.reason = result.reason
        self.state.upsert_launch(ctx.view)

    async def _execute_entry(self, ctx: TokenContext, now_mono: int) -> None:
        pending = ctx.pending_entry
        if pending is None or ctx.last_price_sol <= 0:
            return
        if not trading_control.enabled:
            ctx.pending_entry = None
            if ctx.view is not None:
                ctx.view.reason = "BUY blocat: trading-ul este PAUSED"
                self.state.upsert_launch(ctx.view)
            return
        if len(self.state.open_positions) >= settings.max_open_positions:
            ctx.pending_entry = None
            await self._reject_and_untrack(ctx, "PAPER: limita de poziții deschise atinsă")
            return
        if self.state.available_cash_usd() + 1e-9 < settings.trade_size_usd:
            ctx.pending_entry = None
            await self._reject_and_untrack(ctx, "PAPER: cash insuficient pentru trade")
            return

        try:
            sol_usd = await sol_usd_oracle.price()
        except Exception as exc:
            self.state.set_feed_status("connected", f"SOL/USD oracle: {type(exc).__name__}: {exc}")
            if ctx.view is not None:
                ctx.view.reason = "SELECT, dar aștept SOL/USD oracle pentru fill PAPER"
                self.state.upsert_launch(ctx.view)
            return

        fixed_costs = settings.network_fee_usd + settings.priority_fee_usd
        traded_notional = (settings.trade_size_usd - fixed_costs) / (1 + settings.protocol_fee_pct / 100)
        sol_input = traded_notional / sol_usd
        try:
            impact_bps = buy_price_impact_bps(
                virtual_sol_reserves=ctx.last_virtual_sol_reserves,
                virtual_token_reserves=ctx.last_virtual_token_reserves,
                sol_input=sol_input,
            )
        except ValueError:
            return

        if impact_bps > settings.max_entry_curve_impact_bps:
            ctx.pending_entry = None
            await self._reject_and_untrack(
                ctx,
                f"PAPER: impact BUY {impact_bps:.1f} bps > "
                f"{settings.max_entry_curve_impact_bps:.1f} bps",
            )
            return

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
                f"PAPER BUY ${settings.trade_size_usd:.2f} | latency {actual_latency}ms | "
                f"curve impact {impact_bps:.1f} bps"
            )
            self.state.upsert_launch(ctx.view)

    async def _evaluate_exit(self, ctx: TokenContext, position: Position, now_mono: int) -> None:
        if ctx.pending_exit is not None or ctx.exit_in_flight or ctx.last_price_sol <= 0:
            return
        try:
            sol_usd = await sol_usd_oracle.price()
        except Exception:
            return
        current_price_usd = ctx.last_price_sol * sol_usd
        hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
        tracker = ctx.exit_tracker
        if tracker is None:
            tracker = ExitTracker(peak_price_usd=max(position.entry_fill_price, current_price_usd))
            ctx.exit_tracker = tracker
        reason = self.exit_engine.evaluate(
            position=position,
            current_price_usd=current_price_usd,
            momentum=ctx.latest_momentum,
            hold_seconds=hold_seconds,
            tracker=tracker,
        )
        if reason is not None:
            signal_return_pct = ((current_price_usd / position.entry_fill_price) - 1) * 100
            ctx.pending_exit = PendingExit(
                signal_mono_ms=now_mono,
                target_mono_ms=now_mono + settings.default_latency_ms,
                reason=reason,
                signal_price_usd=current_price_usd,
                signal_return_pct=signal_return_pct,
            )

    async def _execute_exit(self, ctx: TokenContext, now_mono: int) -> None:
        if ctx.exit_in_flight:
            return
        pending = ctx.pending_exit
        position = self._position(ctx)
        if pending is None or position is None or ctx.last_price_sol <= 0:
            return

        ctx.exit_in_flight = True
        try:
            try:
                sol_usd = await sol_usd_oracle.price()
            except Exception:
                return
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
            execution_return_pct = ((reference_price_usd / position.entry_fill_price) - 1) * 100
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

    async def _reject_and_untrack(self, ctx: TokenContext, reason: str) -> None:
        if ctx.view is not None:
            ctx.view.decision = Decision.REJECT
            ctx.view.reason = reason
            self.state.upsert_launch(ctx.view)
        await self.listener.untrack_mint(ctx.mint)
        self.contexts.pop(ctx.mint, None)

    async def _watchdog(self) -> None:
        try:
            while not self._stopping:
                await asyncio.sleep(0.25)
                now_mono = monotonic_ms()
                for ctx in list(self.contexts.values()):
                    position = self._position(ctx)
                    if position is None:
                        if ctx.traded:
                            continue
                        if ctx.pending_entry is not None and not trading_control.enabled:
                            ctx.pending_entry = None
                            if ctx.view is not None:
                                ctx.view.reason = "BUY anulat: trading-ul este PAUSED"
                                self.state.upsert_launch(ctx.view)
                        age_ms = max(0, now_mono - ctx.launch_mono_ms)
                        if age_ms >= 15_000 and ctx.pending_entry is None:
                            await self._reject_and_untrack(ctx, "fără burst calificat în primele 15s")
                        continue

                    if ctx.exit_in_flight:
                        continue
                    if ctx.pending_exit is not None:
                        if now_mono >= ctx.pending_exit.target_mono_ms and ctx.last_virtual_sol_reserves > 0:
                            await self._execute_exit(ctx, now_mono)
                        continue

                    hold_seconds = max(0.0, (now_utc() - position.opened_utc).total_seconds())
                    stale_seconds = max(0.0, (now_mono - ctx.last_trade_mono_ms) / 1000)
                    reason: str | None = None
                    if hold_seconds >= settings.max_hold_seconds:
                        reason = f"max hold {hold_seconds:.1f}s"
                    elif stale_seconds >= settings.stale_exit_seconds and ctx.last_price_sol > 0:
                        reason = f"piață fără trade {stale_seconds:.1f}s"
                    if reason is not None:
                        ctx.pending_exit = PendingExit(
                            signal_mono_ms=now_mono,
                            target_mono_ms=now_mono + settings.default_latency_ms,
                            reason=reason,
                        )
        except asyncio.CancelledError:
            raise
