from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .config import settings
from .control import trading_control
from .execution.migration_paper import MigrationPaperExecutor
from .jupiter import JupiterClient, JupiterQuote, jupiter_client
from .migration_feeds import MigrationEvent, MeteoraMigrationFeed, PumpPortalMigrationFeed
from .models import Decision, LaunchView, Position
from .oracle import sol_usd_oracle
from .solana_rpc import SolanaRpcClient, TokenIdentity, solana_rpc_client
from .state import RuntimeState
from .timeutil import monotonic_ms, now_utc, to_local
from .transcript_filters import TranscriptFilters

LAMPORTS_PER_SOL = 1_000_000_000


@dataclass(slots=True)
class ProviderState:
    status: str = "idle"
    error: str | None = None


@dataclass(slots=True, frozen=True)
class PrebuyRiskCheck:
    decimals: int
    entry_quote: JupiterQuote
    exit_quote: JupiterQuote
    entry_impact_pct: float
    exit_impact_pct: float
    roundtrip_pct: float


class TranscriptMigrationRuntime:
    """Migration sniper described by the user-supplied transcript.

    Detect migration/graduation -> scam/dev/freshness filters -> optional PAPER
    auto-buy. Positions are monitored every 5s and sold manually, 100%, matching
    the transcript. There is intentionally no automatic hard-stop/trailing here.

    Pump.fun migration discovery uses PumpPortal's free migration stream. Meteora,
    token metadata and developer history use standard Solana RPC only.
    """

    def __init__(
        self,
        state: RuntimeState,
        *,
        rpc: SolanaRpcClient = solana_rpc_client,
        jupiter: JupiterClient = jupiter_client,
    ) -> None:
        self.state = state
        self.rpc = rpc
        self.jupiter = jupiter
        self.executor = MigrationPaperExecutor()
        self.filters = TranscriptFilters()
        self.provider_states: dict[str, ProviderState] = {
            "PUMPFUN": ProviderState(),
            "METEORA": ProviderState(),
        }
        self.pump_feed = PumpPortalMigrationFeed(self.on_migration, self.on_feed_status)
        self.meteora_feed = MeteoraMigrationFeed(
            self.rpc, self.on_migration, self.on_feed_status
        )
        self._tasks: list[asyncio.Task] = []
        self._seen_signatures: set[str] = set()
        self._seen_mints: set[str] = set()
        self._last_buy_mono_ms = -10**18

    def _wants(self, source: str) -> bool:
        return settings.launchpad == "BOTH" or settings.launchpad == source

    def on_feed_status(self, source: str, status: str, error: str | None) -> None:
        self.provider_states[source] = ProviderState(status=status, error=error)
        wanted = [s for s in ("PUMPFUN", "METEORA") if self._wants(s)]
        states = [self.provider_states[s] for s in wanted]
        connected = sum(1 for item in states if item.status == "connected")
        errors = [
            f"{s}: {self.provider_states[s].error}"
            for s in wanted
            if self.provider_states[s].error
        ]
        if connected == len(wanted) and wanted:
            aggregate = "connected"
        elif connected:
            aggregate = "partial"
        elif any(item.status == "starting" for item in states):
            aggregate = "starting"
        else:
            aggregate = "disconnected"
        self.state.set_feed_status(aggregate, " | ".join(errors) or None)

    async def start(self) -> None:
        if self._tasks:
            return
        missing: list[str] = []

        if not self.rpc.configured:
            missing.append("SOLANA_HTTP_URL")

        if self._wants("PUMPFUN"):
            if self.pump_feed.configured:
                self.provider_states["PUMPFUN"] = ProviderState("starting")
                self._tasks.append(
                    asyncio.create_task(self.pump_feed.run(), name="pumpburst-pump-migrations")
                )
            else:
                self.provider_states["PUMPFUN"] = ProviderState(
                    "blocked", "PUMPPORTAL_API_KEY lipsește"
                )
                missing.append("PUMPPORTAL_API_KEY")

        if self._wants("METEORA"):
            if self.meteora_feed.configured:
                self.provider_states["METEORA"] = ProviderState("starting")
                self._tasks.append(
                    asyncio.create_task(
                        self.meteora_feed.run(), name="pumpburst-meteora-migrations"
                    )
                )
            else:
                self.provider_states["METEORA"] = ProviderState(
                    "blocked", "SOLANA RPC/WS indisponibil"
                )
                if "SOLANA_HTTP_URL" not in missing:
                    missing.append("SOLANA_RPC")

        self._tasks.append(
            asyncio.create_task(self._monitor_positions(), name="pumpburst-pnl-monitor")
        )
        if missing:
            self.state.set_feed_status(
                "partial" if len(self._tasks) > 1 else "blocked",
                "lipsesc: " + ", ".join(dict.fromkeys(missing)),
            )
        else:
            self.state.set_feed_status("starting", None)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self.rpc.close()
        self.state.set_feed_status("stopped", None)

    def pause_entries(self) -> None:
        trading_control.stop()

    def resume_entries(self) -> None:
        trading_control.start()

    async def _identity(self, event: MigrationEvent) -> TokenIdentity:
        """Resolve only identity fields required by transcript safety filters.

        Token decimals are execution data, not a filter input. Public RPCs can
        briefly lag getTokenSupply for a just-migrated mint, so resolving
        decimals here would incorrectly reject otherwise-verifiable candidates.
        Decimals are resolved later, immediately before PAPER BUY.
        """
        name = (event.name or "").strip()
        symbol = (event.symbol or "").strip()

        if not name or not symbol:
            metadata: tuple[str, str] | None = None
            try:
                metadata = await self.rpc._metaplex_name_symbol(event.mint)
            except Exception:
                metadata = None
            if metadata is None:
                try:
                    metadata = await self.rpc._token2022_name_symbol(event.mint)
                except Exception:
                    metadata = None
            if metadata:
                meta_name, meta_symbol = metadata
                name = name or meta_name
                symbol = symbol or meta_symbol

        if not name or not symbol:
            raise RuntimeError("token name/symbol metadata indisponibilă")

        creator = event.creator or await self.rpc.creator_for_mint(event.mint)
        return TokenIdentity(
            mint=event.mint,
            name=name,
            symbol=symbol,
            decimals=-1,
            creator=creator,
        )

    async def _buy_decimals(self, mint: str) -> int:
        """Resolve decimals at execution time with a short propagation retry."""
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                decimals = await self.rpc.token_decimals(mint)
                if decimals < 0:
                    raise RuntimeError("token decimals invalid")
                return decimals
            except Exception as exc:
                last_error = exc
                if attempt < 5:
                    await asyncio.sleep(0.25 * (attempt + 1))
        raise RuntimeError(f"token decimals indisponibile pentru BUY: {last_error}")

    async def _mint_authorities(self, mint: str) -> tuple[str | None, str | None]:
        """Read mint/freeze authorities directly from the SPL mint account."""
        result = await self.rpc.rpc(
            "getAccountInfo",
            [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}],
        )
        if not isinstance(result, dict):
            raise RuntimeError("mint account indisponibil")
        value = result.get("value")
        if not isinstance(value, dict):
            raise RuntimeError("mint account indisponibil")
        data = value.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else None
        info = parsed.get("info") if isinstance(parsed, dict) else None
        if not isinstance(info, dict):
            raise RuntimeError("mint account nu poate fi verificat jsonParsed")
        if "mintAuthority" not in info or "freezeAuthority" not in info:
            raise RuntimeError("mint/freeze authority indisponibilă")
        mint_authority = info.get("mintAuthority")
        freeze_authority = info.get("freezeAuthority")
        return (
            str(mint_authority) if mint_authority else None,
            str(freeze_authority) if freeze_authority else None,
        )

    async def _entry_quote(self, mint: str) -> JupiterQuote:
        amount = int(round(settings.buy_amount_sol * LAMPORTS_PER_SOL))
        last_error: Exception | None = None
        for attempt in range(5):
            try:
                return await self.jupiter.quote_exact_in(
                    input_mint=settings.wrapped_sol_mint,
                    output_mint=mint,
                    amount_raw=amount,
                )
            except Exception as exc:
                last_error = exc
                if attempt < 4:
                    await asyncio.sleep(0.20 * (attempt + 1))
        raise RuntimeError(f"fără quote BUY după migrare: {last_error}")

    async def _exitability_quote(self, mint: str, token_amount_raw: int) -> JupiterQuote:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                return await self.jupiter.quote_exact_in(
                    input_mint=mint,
                    output_mint=settings.wrapped_sol_mint,
                    amount_raw=token_amount_raw,
                )
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.25 * (attempt + 1))
        raise RuntimeError(f"RUG GUARD: fără quote SELL 100%: {last_error}")

    async def _prebuy_risk_check(
        self, mint: str, identity: TokenIdentity
    ) -> PrebuyRiskCheck:
        mint_authority, freeze_authority = await self._mint_authorities(mint)
        if settings.require_revoked_mint_authority and mint_authority:
            raise RuntimeError("RUG GUARD: mint authority activă")
        if settings.require_revoked_freeze_authority and freeze_authority:
            raise RuntimeError("RUG GUARD: freeze authority activă")

        decimals = identity.decimals
        if decimals < 0:
            decimals = await self._buy_decimals(mint)

        entry_quote = await self._entry_quote(mint)
        entry_impact_pct = max(0.0, entry_quote.price_impact_pct * 100.0)
        if entry_impact_pct > settings.prebuy_max_price_impact_pct:
            raise RuntimeError(
                f"RUG GUARD: BUY impact {entry_impact_pct:.2f}% > "
                f"{settings.prebuy_max_price_impact_pct:.2f}%"
            )

        exit_quote = await self._exitability_quote(mint, entry_quote.out_amount)
        exit_impact_pct = max(0.0, exit_quote.price_impact_pct * 100.0)
        if exit_impact_pct > settings.prebuy_max_price_impact_pct:
            raise RuntimeError(
                f"RUG GUARD: SELL impact {exit_impact_pct:.2f}% > "
                f"{settings.prebuy_max_price_impact_pct:.2f}%"
            )

        input_lamports = int(round(settings.buy_amount_sol * LAMPORTS_PER_SOL))
        roundtrip_pct = (
            exit_quote.out_amount / input_lamports * 100.0 if input_lamports > 0 else 0.0
        )
        if roundtrip_pct < settings.prebuy_min_roundtrip_pct:
            raise RuntimeError(
                f"RUG GUARD: round-trip {roundtrip_pct:.2f}% < "
                f"{settings.prebuy_min_roundtrip_pct:.2f}%"
            )

        return PrebuyRiskCheck(
            decimals=decimals,
            entry_quote=entry_quote,
            exit_quote=exit_quote,
            entry_impact_pct=entry_impact_pct,
            exit_impact_pct=exit_impact_pct,
            roundtrip_pct=roundtrip_pct,
        )

    async def on_migration(self, event: MigrationEvent) -> None:
        self.state.note_feed_event()
        if event.signature in self._seen_signatures or event.mint in self._seen_mints:
            return
        self._seen_signatures.add(event.signature)
        self._seen_mints.add(event.mint)

        try:
            identity = await self._identity(event)
        except Exception as exc:
            # Name/symbol/creator are safety inputs. Do not bypass transcript
            # filters when standard RPC/feed data cannot prove token identity.
            fallback_name = event.name or event.symbol or event.mint[:8]
            fallback_symbol = event.symbol or event.name or event.mint[:6]
            view = LaunchView(
                mint=event.mint,
                symbol=fallback_symbol,
                name=fallback_name,
                launch_utc=event.occurred_utc,
                launch_local=to_local(event.occurred_utc),
                decision=Decision.REJECT,
                reason=f"identity/metadata RPC indisponibilă: {type(exc).__name__}: {exc}",
                source=event.source,
                creator=event.creator,
                migration_signature=event.signature,
                pool_address=event.pool_address,
            )
            self.state.upsert_launch(view)
            return

        dev_count: int | None = None
        dev_error: str | None = None
        if identity.creator:
            try:
                dev_count = await self.rpc.count_recent_token_creations(identity.creator)
            except Exception as exc:
                dev_error = f"dev history RPC: {type(exc).__name__}: {exc}"

        view = LaunchView(
            mint=event.mint,
            symbol=identity.symbol,
            name=identity.name,
            launch_utc=event.occurred_utc,
            launch_local=to_local(event.occurred_utc),
            decision=Decision.WATCH,
            reason="migration detectată; rulez filtrele",
            source=event.source,
            creator=identity.creator,
            dev_token_count=dev_count,
            migration_signature=event.signature,
            pool_address=event.pool_address,
        )
        self.state.upsert_launch(view)

        result = self.filters.evaluate(
            name=identity.name,
            migration_utc=event.occurred_utc,
            creator=identity.creator,
            dev_token_count=dev_count,
        )
        if not result.passed:
            view.decision = Decision.REJECT
            view.reason = result.reason + (f" | {dev_error}" if dev_error else "")
            self.state.upsert_launch(view)
            return

        view.decision = Decision.SELECT
        view.reason = result.reason
        if not trading_control.enabled:
            view.reason += " | AUTO BUY OFF / PAUSED"
            self.state.upsert_launch(view)
            return

        now_mono = monotonic_ms()
        cooldown_ms = int(settings.cooldown_seconds * 1000)
        elapsed_since_buy = now_mono - self._last_buy_mono_ms
        if elapsed_since_buy < cooldown_ms:
            view.decision = Decision.REJECT
            view.reason = (
                f"cooldown: mai sunt {(cooldown_ms - elapsed_since_buy) / 1000:.2f}s"
            )
            self.state.upsert_launch(view)
            return
        if len(self.state.open_positions) >= settings.max_open_positions:
            view.decision = Decision.REJECT
            view.reason = "limită poziții deschise"
            self.state.upsert_launch(view)
            return
        if not self.jupiter.configured:
            view.decision = Decision.REJECT
            view.reason = "PAPER BUY imposibil: Jupiter indisponibil"
            self.state.upsert_launch(view)
            return

        try:
            await self._paper_buy(view, identity, event)
        except Exception as exc:
            view.decision = Decision.REJECT
            view.reason = f"PAPER BUY eșuat: {type(exc).__name__}: {exc}"
            self.state.upsert_launch(view)

    async def _paper_buy(
        self, view: LaunchView, identity: TokenIdentity, event: MigrationEvent
    ) -> None:
        risk = await self._prebuy_risk_check(event.mint, identity)
        quote = risk.entry_quote
        token_quantity = quote.out_amount / (10**risk.decimals)
        sol_usd = await sol_usd_oracle.price()
        position = self.executor.open_quoted(
            mint=event.mint,
            symbol=identity.symbol,
            source=event.source,
            token_quantity=token_quantity,
            trade_sol=settings.buy_amount_sol,
            sol_usd=sol_usd,
            actual_price_impact_bps=quote.price_impact_pct * 10_000,
            metadata={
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
            },
        )
        if self.state.available_cash_usd() + 1e-9 < position.wallet_budget_usd:
            raise RuntimeError("cash PAPER insuficient")
        self.state.add_position(position)
        self._last_buy_mono_ms = monotonic_ms()
        view.decision = Decision.SELECT
        view.reason = (
            f"PAPER BUY {settings.buy_amount_sol:.3f} SOL | {event.source} migration | "
            f"RUG GUARD PASS rt={risk.roundtrip_pct:.1f}% | pricing=JUPITER | live_route="
            f"{'PUMPPORTAL' if event.source == 'PUMPFUN' else 'JUPITER'} | "
            f"slippage tolerance {settings.slippage_pct:.0f}%"
        )
        self.state.upsert_launch(view)

    async def _quote_position_to_sol(self, position: Position) -> JupiterQuote:
        raw_quantity = int(position.metadata.get("token_quantity_raw") or 0)
        if raw_quantity <= 0:
            decimals = int(position.metadata.get("token_decimals") or 0)
            raw_quantity = int(round(position.quantity * (10**decimals)))
        return await self.jupiter.quote_exact_in(
            input_mint=position.mint,
            output_mint=settings.wrapped_sol_mint,
            amount_raw=raw_quantity,
        )

    async def _monitor_positions(self) -> None:
        try:
            while True:
                await asyncio.sleep(settings.monitor_interval_seconds)
                if not self.state.open_positions or not self.jupiter.configured:
                    continue
                try:
                    sol_usd = await sol_usd_oracle.price()
                except Exception:
                    continue
                for position in list(self.state.open_positions.values()):
                    try:
                        quote = await self._quote_position_to_sol(position)
                    except Exception as exc:
                        position.metadata["mark_error"] = f"{type(exc).__name__}: {exc}"
                        continue
                    sol_out = quote.out_amount / LAMPORTS_PER_SOL
                    gross_usd = sol_out * sol_usd
                    source = str(position.metadata.get("source") or "")
                    service_pct = (
                        settings.pumpportal_service_fee_pct if source == "PUMPFUN" else 0.0
                    )
                    net_usd = (
                        gross_usd
                        - gross_usd * service_pct / 100
                        - settings.priority_fee_sol * sol_usd
                        - settings.network_fee_usd
                    )
                    pnl = net_usd - position.wallet_budget_usd
                    position.metadata.update(
                        {
                            "mark_sol": sol_out,
                            "mark_net_usd": net_usd,
                            "paper_pnl_usd": pnl,
                            "paper_return_pct": pnl / position.wallet_budget_usd * 100,
                            "mark_price_impact_bps": quote.price_impact_pct * 10_000,
                            "last_mark_utc": now_utc().isoformat(timespec="milliseconds"),
                        }
                    )
                    position.metadata.pop("mark_error", None)
                    if self.state.store is not None:
                        self.state.store.save_position(position)
        except asyncio.CancelledError:
            raise

    async def manual_sell(self, position_id: str) -> dict:
        position = self.state.open_positions.get(position_id)
        if position is None:
            raise KeyError("poziția nu există")
        if not self.jupiter.configured:
            raise RuntimeError("Jupiter indisponibil")
        quote = await self._quote_position_to_sol(position)
        sol_out = quote.out_amount / LAMPORTS_PER_SOL
        sol_usd = await sol_usd_oracle.price()
        trade = self.executor.close_quoted(
            position=position,
            quoted_sol_out=sol_out,
            sol_usd=sol_usd,
            actual_price_impact_bps=quote.price_impact_pct * 10_000,
            metadata={"manual": True, "allowed_slippage_pct": settings.slippage_pct},
        )
        self.state.close_position(trade)
        return trade.as_json()
