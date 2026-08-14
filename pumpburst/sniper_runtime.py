from __future__ import annotations

import asyncio
from collections import deque
import json
import logging

from .config import settings
from .control import trading_control
from .models import Decision, MomentumState, Position
from .momentum import BurstEngine, MarketSample, MomentumResult
from .pumpfun import (
    PumpCreateEvent,
    PumpLogsListener,
    PumpTradeEvent,
    decode_program_data_logs,
)
from .runtime import PendingExit, PumpBurstRuntime, TokenContext
from .timeutil import monotonic_ms, now_utc

logger = logging.getLogger(__name__)


class SniperPumpLogsListener(PumpLogsListener):
    """Low-latency Pump listener used only by the PAPER launch sniper.

    The global Pump program subscription now carries the first trades for mints
    we just saw being created. We no longer wait for the per-mint subscription
    acknowledgement before observing those first trades. A signature cache
    prevents the same trade being counted twice once the per-mint subscription
    also becomes active.
    """

    COMMITMENT = "processed"
    SIGNATURE_CACHE_SIZE = 8192

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._seen_signatures: set[str] = set()
        self._seen_signature_order: deque[str] = deque()

    def _claim_signature(self, signature: str) -> bool:
        if signature in self._seen_signatures:
            return False
        self._seen_signatures.add(signature)
        self._seen_signature_order.append(signature)
        while len(self._seen_signature_order) > self.SIGNATURE_CACHE_SIZE:
            old = self._seen_signature_order.popleft()
            self._seen_signatures.discard(old)
        return True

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

    async def _dispatch_notification(self, subscription_id: int, value: dict) -> None:
        if value.get("err") is not None:
            return
        signature = str(value.get("signature") or "")
        logs = value.get("logs") or []
        if not signature or not self._claim_signature(signature):
            return

        mint_scope = self._subscription_mints.get(subscription_id)
        if mint_scope is not None:
            # Once a mint-specific subscription is active, keep the battle-tested
            # base decoding/fallback path. Signature de-duplication above makes it
            # harmless if the global subscription already delivered this tx.
            await super()._dispatch_notification(subscription_id, value)
            return

        # Global Pump subscription: decode program-data immediately. Create is
        # handled first, which puts the mint in _tracked_mints; any Buy/Sell event
        # from the same launch transaction can then be forwarded immediately.
        events = decode_program_data_logs(logs)
        if not events:
            # Keep the old confirmed HTTP fallback only for Create notifications.
            # For ordinary global trade traffic we intentionally avoid RPC calls.
            if self._looks_like_create(logs):
                await super()._dispatch_notification(subscription_id, value)
            return

        for event in events:
            if isinstance(event, PumpCreateEvent):
                if not event.is_sol_paired:
                    continue
                await self.track_mint(event.mint)
                await self.on_event(event)
            elif isinstance(event, PumpTradeEvent) and event.mint in self._tracked_mints:
                await self.on_event(event)


class SniperBurstRuntime(PumpBurstRuntime):
    """Fast PAPER launch-sniper runtime.

    Entry is a launch micro-burst: the initial Create price is sampled, three
    early Pump trades are required so acceleration is measurable, and we refuse
    to chase a token that has already moved more than 8% from Create before entry.
    Exit remains the short scalp policy added for the previous PAPER iteration.
    """

    WATCHDOG_INTERVAL_SECONDS = 0.01
    ENTRY_LATENCY_MS = 25
    ENTRY_MIN_AGE_MS = 100
    ENTRY_MAX_AGE_MS = 1500
    ENTRY_MIN_SAMPLES = 4
    ENTRY_MIN_PRICE_CHANGE_PCT = 0.75
    ENTRY_MIN_TRADES_PER_SEC = 2.0
    ENTRY_MIN_NET_FLOW_SOL_PER_SEC = 0.02
    ENTRY_MIN_ACCELERATION_PCT_S2 = 0.02
    ENTRY_MIN_BUY_SELL_RATIO = 1.5
    ENTRY_CONFIRMATIONS_REQUIRED = 1
    MAX_ENTRY_MOVE_PCT = 8.0

    EXIT_LATENCY_MS = 25
    TAKE_PROFIT_PCT = 10.0
    TRAILING_ACTIVATION_PCT = 8.0
    TRAILING_DRAWDOWN_PCT = 2.5
    MAX_HOLD_SECONDS = 5.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.listener = SniperPumpLogsListener(self.on_event, self.on_feed_status)
        self._sniper_entry_lock = asyncio.Lock()

    @classmethod
    def _new_entry_engine(cls) -> BurstEngine:
        return BurstEngine(
            min_age_ms=cls.ENTRY_MIN_AGE_MS,
            max_age_ms=cls.ENTRY_MAX_AGE_MS,
            min_samples=cls.ENTRY_MIN_SAMPLES,
            min_price_change_pct=cls.ENTRY_MIN_PRICE_CHANGE_PCT,
            min_trades_per_sec=cls.ENTRY_MIN_TRADES_PER_SEC,
            min_net_flow_sol_per_sec=cls.ENTRY_MIN_NET_FLOW_SOL_PER_SEC,
            min_acceleration_pct_s2=cls.ENTRY_MIN_ACCELERATION_PCT_S2,
            min_buy_sell_ratio=cls.ENTRY_MIN_BUY_SELL_RATIO,
            confirmations_required=cls.ENTRY_CONFIRMATIONS_REQUIRED,
        )

    @classmethod
    def _entry_move_too_late(cls, result: MomentumResult | None) -> bool:
        return bool(result is not None and result.price_change_pct > cls.MAX_ENTRY_MOVE_PCT)

    @classmethod
    def _retime_pending_entry(cls, ctx: TokenContext) -> None:
        if ctx.pending_entry is not None:
            ctx.pending_entry.target_mono_ms = (
                ctx.pending_entry.signal_mono_ms + cls.ENTRY_LATENCY_MS
            )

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

    async def _on_create(self, event: PumpCreateEvent) -> None:
        await super()._on_create(event)
        ctx = self.contexts.get(event.mint)
        if ctx is None:
            return

        # Replace the old one-second BurstEngine immediately after Create. Seed
        # it with the deterministic Pump Create curve price so the next three trade
        # events can measure both launch movement and actual acceleration.
        ctx.engine = self._new_entry_engine()
        if ctx.last_price_sol > 0:
            ctx.engine.add(
                MarketSample(
                    elapsed_ms=0,
                    price=ctx.last_price_sol,
                    trades_total=0,
                    buy_sol_total=0.0,
                    sell_sol_total=0.0,
                )
            )

    async def _on_trade(self, event: PumpTradeEvent) -> None:
        await super()._on_trade(event)
        ctx = self.contexts.get(event.mint)
        if ctx is None or ctx.position_id is not None or ctx.traded:
            return

        if self._entry_move_too_late(ctx.latest_momentum):
            ctx.pending_entry = None
            await self._reject_and_untrack(
                ctx,
                f"entry chase blocked: launch move {ctx.latest_momentum.price_change_pct:+.2f}% "
                f"> +{self.MAX_ENTRY_MOVE_PCT:.2f}%",
            )
            return

        if ctx.pending_entry is not None:
            self._retime_pending_entry(ctx)
            if ctx.view is not None:
                ctx.view.reason = (
                    f"FAST BUY pending {self.ENTRY_LATENCY_MS}ms | "
                    f"{ctx.pending_entry.signal_reason}"
                )
                self.state.upsert_launch(ctx.view)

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
            and not SniperBurstRuntime._entry_move_too_late(result)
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
            if self._entry_move_too_late(ctx.latest_momentum):
                ctx.pending_entry = None
                move = ctx.latest_momentum.price_change_pct if ctx.latest_momentum else 0.0
                await self._reject_and_untrack(
                    ctx,
                    f"entry chase blocked: launch move {move:+.2f}% "
                    f"> +{self.MAX_ENTRY_MOVE_PCT:.2f}%",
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
        """Scalp exit policy for LEGACY_BURST only."""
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
