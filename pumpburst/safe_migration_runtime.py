from __future__ import annotations

import asyncio
from datetime import datetime

from .config import settings
from .control import trading_control
from .migration_exit_guard import MigrationExitGuard
from .migration_feeds import MigrationEvent
from .migration_runtime import LAMPORTS_PER_SOL, TranscriptMigrationRuntime
from .models import LaunchView, Position
from .oracle import sol_usd_oracle
from .solana_rpc import TokenIdentity
from .timeutil import monotonic_ms, now_utc


class SafeMigrationRuntime(TranscriptMigrationRuntime):
    """Race-safe migration runtime with post-buy anti-rug protection.

    The base runtime remains the source of feed discovery, identity resolution,
    transcript filters and pre-buy RugGuard. This subclass makes the actual
    entry decision atomic and adds deterministic automatic PAPER exits.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._entry_lock = asyncio.Lock()
        self._exit_lock = asyncio.Lock()
        self.exit_guard = MigrationExitGuard()

    def resume_entries(self) -> None:
        """Start a fresh trading session without touching PAPER ledger state."""
        self.filters.reset_session()
        for position in self.state.open_positions.values():
            token_name = position.metadata.get("token_name")
            if isinstance(token_name, str) and token_name.strip():
                self.filters.mark_name(token_name)
        self.state.reset_trading_session()
        trading_control.start()

    async def on_migration(self, event: MigrationEvent) -> None:
        """Process only unique migrations belonging to the active START session."""
        if event.signature in self._seen_signatures or event.mint in self._seen_mints:
            return

        if not trading_control.enabled or not self._event_is_from_current_start(event):
            self._seen_signatures.add(event.signature)
            self._seen_mints.add(event.mint)
            self.state.note_feed_event(session=False)
            return

        await super().on_migration(event)

    async def _mint_authorities(self, mint: str) -> tuple[str | None, str | None]:
        """Retry just-migrated mint propagation before failing closed."""
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                return await super()._mint_authorities(mint)
            except Exception as exc:
                last_error = exc
                if attempt < 5:
                    await asyncio.sleep(0.20 * (attempt + 1))
        raise RuntimeError(f"mint account indisponibil după retry: {last_error}")

    @staticmethod
    def _event_is_from_current_start(event: MigrationEvent) -> bool:
        started = trading_control.started_utc
        if not started:
            return False
        try:
            started_dt = datetime.fromisoformat(started)
        except ValueError:
            return False
        return event.occurred_utc >= started_dt

    async def _paper_buy(
        self, view: LaunchView, identity: TokenIdentity, event: MigrationEvent
    ) -> None:
        """Serialize and revalidate the entire entry immediately before commit."""
        async with self._entry_lock:
            if not trading_control.enabled:
                raise RuntimeError("STOP activ înainte de BUY")
            if not self._event_is_from_current_start(event):
                raise RuntimeError("migrare anterioară ultimului START; BUY anulat")

            control_generation = trading_control.generation
            age_seconds = max(0.0, (now_utc() - event.occurred_utc).total_seconds())
            if age_seconds > settings.migration_fresh_seconds:
                raise RuntimeError(
                    f"migrare stale după coada de BUY: {age_seconds:.1f}s > "
                    f"{settings.migration_fresh_seconds:.1f}s"
                )

            if self.filters.is_duplicate(identity.name):
                raise RuntimeError("duplicate name în sesiunea START")

            now_mono = monotonic_ms()
            cooldown_ms = int(settings.cooldown_seconds * 1000)
            elapsed_since_buy = now_mono - self._last_buy_mono_ms
            if elapsed_since_buy < cooldown_ms:
                raise RuntimeError(
                    f"cooldown atomic: mai sunt "
                    f"{(cooldown_ms - elapsed_since_buy) / 1000:.2f}s"
                )
            if len(self.state.open_positions) >= settings.max_open_positions:
                raise RuntimeError("limită poziții deschise (atomic)")
            if not self.jupiter.configured:
                raise RuntimeError("Jupiter indisponibil")

            risk = await self._prebuy_risk_check(event.mint, identity)
            quote = risk.entry_quote
            token_quantity = quote.out_amount / (10**risk.decimals)
            sol_usd = await sol_usd_oracle.price()

            if (
                not trading_control.enabled
                or trading_control.generation != control_generation
                or not self._event_is_from_current_start(event)
            ):
                raise RuntimeError("STOP/control schimbat în timpul pre-buy; BUY anulat")

            position = self.executor.open_quoted(
                mint=event.mint,
                symbol=identity.symbol,
                source=event.source,
                token_quantity=token_quantity,
                trade_sol=settings.buy_amount_sol,
                sol_usd=sol_usd,
                actual_price_impact_bps=quote.price_impact_pct * 10_000,
                metadata={
                    "token_name": identity.name,
                    "token_decimals": risk.decimals,
                    "token_quantity_raw": quote.out_amount,
                    "creator": identity.creator,
                    "dev_token_count": view.dev_token_count,
                    "migration_signature": event.signature,
                    "pool_address": event.pool_address,
                    "quote_other_amount_threshold": quote.other_amount_threshold,
                    "prebuy_roundtrip_pct": risk.roundtrip_pct,
                    "prebuy_entry_impact_pct": risk.entry_impact_pct,
                    "prebuy_exit_impact_pct": risk.exit_impact_pct,
                    "prebuy_sell_quote_sol": risk.exit_quote.out_amount / LAMPORTS_PER_SOL,
                    "entry_control_generation": control_generation,
                },
            )
            if self.state.available_cash_usd() + 1e-9 < position.wallet_budget_usd:
                raise RuntimeError("cash PAPER insuficient")

            self.state.add_position(position)
            self.filters.mark_name(identity.name)
            self._last_buy_mono_ms = monotonic_ms()
            view.reason = (
                f"PAPER BUY {settings.buy_amount_sol:.3f} SOL | {event.source} migration | "
                f"RUG GUARD PASS rt={risk.roundtrip_pct:.1f}% | EXIT GUARD ON | "
                f"pricing=JUPITER | live_route="
                f"{'PUMPPORTAL' if event.source == 'PUMPFUN' else 'JUPITER'} | "
                f"slippage tolerance {settings.slippage_pct:.0f}%"
            )
            self.state.upsert_launch(view)

    @staticmethod
    def _provider_error(exc: Exception) -> bool:
        text = f"{type(exc).__name__}: {exc}".casefold()
        markers = (
            "429",
            "rate limit",
            "timeout",
            "timed out",
            "connecterror",
            "connection",
            "502",
            "503",
            "504",
        )
        return any(marker in text for marker in markers)

    @staticmethod
    def _append_mark_history(
        position: Position,
        *,
        mark_sol: float,
        net_usd: float,
        return_pct: float,
        sell_impact_pct: float,
    ) -> None:
        history = position.metadata.get("mark_history")
        if not isinstance(history, list):
            history = []
        history.append(
            {
                "utc": now_utc().isoformat(timespec="milliseconds"),
                "mark_sol": mark_sol,
                "net_usd": net_usd,
                "return_pct": return_pct,
                "sell_impact_pct": sell_impact_pct,
            }
        )
        limit = settings.exit_guard_mark_history_limit
        if len(history) > limit:
            history = history[-limit:]
        position.metadata["mark_history"] = history

    async def _write_off_if_dead_and_unsellable(
        self, position: Position, exc: Exception
    ) -> bool:
        """Write off only a previously-dead token, never a provider outage."""
        meta = position.metadata
        now = now_utc()
        first = meta.get("exit_guard_quote_error_first_utc")
        if not first:
            meta["exit_guard_quote_error_first_utc"] = now.isoformat(timespec="milliseconds")
            return False
        try:
            first_dt = datetime.fromisoformat(str(first))
        except ValueError:
            meta["exit_guard_quote_error_first_utc"] = now.isoformat(timespec="milliseconds")
            return False

        last_return = meta.get("paper_return_pct")
        dead_before_failure = (
            isinstance(last_return, (int, float))
            and float(last_return) <= -settings.exit_guard_dead_return_pct
        )
        elapsed = max(0.0, (now - first_dt).total_seconds())
        if (
            settings.exit_guard_enabled
            and dead_before_failure
            and elapsed >= settings.exit_guard_unsellable_writeoff_seconds
            and not self._provider_error(exc)
        ):
            trade = self.executor.write_off(
                position=position,
                reason=(
                    f"EXIT GUARD UNSELLABLE WRITE-OFF after {elapsed:.0f}s; "
                    f"last return {float(last_return):+.2f}%"
                ),
                metadata={"last_quote_error": f"{type(exc).__name__}: {exc}"},
            )
            self.state.close_position(trade)
            return True
        return False

    async def _monitor_one_position(self, position: Position, sol_usd: float) -> None:
        async with self._exit_lock:
            if position.position_id not in self.state.open_positions:
                return
            try:
                quote = await self._quote_position_to_sol(position)
            except Exception as exc:
                position.metadata["mark_error"] = f"{type(exc).__name__}: {exc}"
                position.metadata["exit_guard_quote_failures"] = int(
                    position.metadata.get("exit_guard_quote_failures") or 0
                ) + 1
                if await self._write_off_if_dead_and_unsellable(position, exc):
                    return
                if self.state.store is not None:
                    self.state.store.save_position(position)
                return

            position.metadata.pop("mark_error", None)
            position.metadata.pop("exit_guard_quote_error_first_utc", None)
            position.metadata["exit_guard_quote_failures"] = 0

            sol_out = quote.out_amount / LAMPORTS_PER_SOL
            gross_usd = sol_out * sol_usd
            source = str(position.metadata.get("source") or "")
            service_pct = settings.pumpportal_service_fee_pct if source == "PUMPFUN" else 0.0
            net_usd = (
                gross_usd
                - gross_usd * service_pct / 100
                - settings.priority_fee_sol * sol_usd
                - settings.network_fee_usd
            )
            pnl = net_usd - position.wallet_budget_usd
            return_pct = pnl / position.wallet_budget_usd * 100
            sell_impact_pct = max(0.0, quote.price_impact_pct * 100.0)
            mark_utc = now_utc().isoformat(timespec="milliseconds")
            position.metadata.update(
                {
                    "mark_sol": sol_out,
                    "mark_net_usd": net_usd,
                    "paper_pnl_usd": pnl,
                    "paper_return_pct": return_pct,
                    "mark_price_impact_bps": quote.price_impact_pct * 10_000,
                    "last_mark_utc": mark_utc,
                }
            )
            self._append_mark_history(
                position,
                mark_sol=sol_out,
                net_usd=net_usd,
                return_pct=return_pct,
                sell_impact_pct=sell_impact_pct,
            )

            if settings.exit_guard_enabled:
                decision = self.exit_guard.evaluate(
                    position=position,
                    return_pct=return_pct,
                    sell_impact_pct=sell_impact_pct,
                )
                if decision.reason:
                    trade = self.executor.close_quoted(
                        position=position,
                        quoted_sol_out=sol_out,
                        sol_usd=sol_usd,
                        actual_price_impact_bps=quote.price_impact_pct * 10_000,
                        reason=decision.reason,
                        metadata={
                            "automatic": True,
                            "exit_guard": True,
                            "mark_return_pct": return_pct,
                            "sell_impact_pct": sell_impact_pct,
                        },
                    )
                    self.state.close_position(trade)
                    return

            if self.state.store is not None:
                self.state.store.save_position(position)

    @staticmethod
    def _post_buy_monitor_interval(position: Position, now: datetime | None = None) -> float:
        """Adaptive cadence for post-BUY anti-rug checks only."""
        now = now or now_utc()
        age = max(0.0, (now - position.opened_utc).total_seconds())
        if age < settings.exit_guard_fastest_window_seconds:
            return settings.exit_guard_fastest_interval_seconds
        if age < settings.exit_guard_fast_window_seconds:
            return settings.exit_guard_fast_interval_seconds
        return settings.monitor_interval_seconds

    async def _monitor_positions(self) -> None:
        """Tick every second, but quote each position only when its age-based cadence is due.

        This removes the old 5-second blind spot immediately after BUY without
        increasing the normal quote rate for positions older than one minute.
        """
        try:
            while True:
                await asyncio.sleep(min(1.0, settings.exit_guard_fastest_interval_seconds))
                if not self.state.open_positions or not self.jupiter.configured:
                    continue

                now = now_utc()
                now_mono = monotonic_ms()
                due: list[Position] = []
                for position in list(self.state.open_positions.values()):
                    interval_ms = int(self._post_buy_monitor_interval(position, now) * 1000)
                    last_raw = position.metadata.get("exit_guard_last_poll_mono_ms")
                    last = int(last_raw) if isinstance(last_raw, (int, float)) else None
                    if last is None or now_mono - last >= interval_ms:
                        position.metadata["exit_guard_last_poll_mono_ms"] = now_mono
                        due.append(position)

                if not due:
                    continue
                try:
                    sol_usd = await sol_usd_oracle.price()
                except Exception:
                    continue
                for position in due:
                    await self._monitor_one_position(position, sol_usd)
        except asyncio.CancelledError:
            raise

    async def manual_sell(self, position_id: str) -> dict:
        """Serialize manual and automatic exits to prevent double-close races."""
        async with self._exit_lock:
            return await super().manual_sell(position_id)
