from __future__ import annotations

from uuid import uuid4

from pumpburst.config import settings
from pumpburst.models import ClosedTrade, Position
from pumpburst.timeutil import monotonic_ms, now_utc, to_local


class MigrationPaperExecutor:
    """PAPER accounting from executable-route quotes.

    The transcript's 15% slippage is a maximum tolerance. It is deliberately not
    applied as a guaranteed 15% adverse fill. Entry/exit prices come from quotes.
    """

    def open_quoted(
        self,
        *,
        mint: str,
        symbol: str,
        source: str,
        token_quantity: float,
        trade_sol: float,
        sol_usd: float,
        actual_price_impact_bps: float,
        metadata: dict | None = None,
    ) -> Position:
        if token_quantity <= 0 or trade_sol <= 0 or sol_usd <= 0:
            raise ValueError("invalid quoted entry")
        trade_usd = trade_sol * sol_usd
        service_fee_pct = settings.pumpportal_service_fee_pct if source == "PUMPFUN" else 0.0
        service_fee_usd = trade_usd * service_fee_pct / 100
        priority_fee_usd = settings.priority_fee_sol * sol_usd
        total_wallet_debit = trade_usd + service_fee_usd + priority_fee_usd + settings.network_fee_usd
        price = trade_usd / token_quantity
        opened_utc = now_utc()
        return Position(
            position_id=uuid4().hex,
            mint=mint,
            symbol=symbol,
            opened_utc=opened_utc,
            opened_local=to_local(opened_utc),
            entry_reference_price=price,
            entry_fill_price=price,
            quantity=token_quantity,
            wallet_budget_usd=total_wallet_debit,
            traded_notional_usd=trade_usd,
            protocol_fee_usd=service_fee_usd,
            network_fee_usd=settings.network_fee_usd,
            priority_fee_usd=priority_fee_usd,
            entry_slippage_bps=actual_price_impact_bps,
            latency_ms=0,
            metadata={
                "source": source,
                "buy_amount_sol": trade_sol,
                "allowed_slippage_pct": settings.slippage_pct,
                "paper_pricing_source": "JUPITER_QUOTE",
                "intended_live_route": "PUMPPORTAL" if source == "PUMPFUN" else "JUPITER",
                "opened_monotonic_ms": monotonic_ms(),
                **(metadata or {}),
            },
        )

    @staticmethod
    def _hold_ms(position: Position, closed_utc) -> int:
        opened_mono = position.metadata.get("opened_monotonic_ms")
        current_mono = monotonic_ms()
        if isinstance(opened_mono, (int, float)) and 0 <= opened_mono <= current_mono:
            return int(current_mono - opened_mono)
        return max(0, int((closed_utc - position.opened_utc).total_seconds() * 1000))

    def close_quoted(
        self,
        *,
        position: Position,
        quoted_sol_out: float,
        sol_usd: float,
        actual_price_impact_bps: float,
        reason: str = "manual sell 100% (transcript)",
        metadata: dict | None = None,
    ) -> ClosedTrade:
        if quoted_sol_out <= 0 or sol_usd <= 0:
            raise ValueError("invalid quoted exit")
        gross_exit_usd = quoted_sol_out * sol_usd
        source = str(position.metadata.get("source") or "")
        service_fee_pct = settings.pumpportal_service_fee_pct if source == "PUMPFUN" else 0.0
        service_fee_usd = gross_exit_usd * service_fee_pct / 100
        priority_fee_usd = settings.priority_fee_sol * sol_usd
        net_exit_usd = (
            gross_exit_usd
            - service_fee_usd
            - priority_fee_usd
            - settings.network_fee_usd
        )
        pnl = net_exit_usd - position.wallet_budget_usd
        return_pct = pnl / position.wallet_budget_usd * 100
        closed_utc = now_utc()
        exit_fill_price = gross_exit_usd / position.quantity
        return ClosedTrade(
            position_id=position.position_id,
            mint=position.mint,
            symbol=position.symbol,
            opened_utc=position.opened_utc,
            closed_utc=closed_utc,
            opened_local=position.opened_local,
            closed_local=to_local(closed_utc),
            quantity=position.quantity,
            entry_fill_price=position.entry_fill_price,
            exit_reference_price=exit_fill_price,
            exit_fill_price=exit_fill_price,
            gross_exit_usd=gross_exit_usd,
            exit_protocol_fee_usd=service_fee_usd,
            exit_network_fee_usd=settings.network_fee_usd,
            exit_priority_fee_usd=priority_fee_usd,
            net_exit_usd=net_exit_usd,
            total_entry_cost_usd=position.wallet_budget_usd,
            pnl_usd=pnl,
            return_pct=return_pct,
            exit_slippage_bps=actual_price_impact_bps,
            exit_reason=reason,
            hold_ms=self._hold_ms(position, closed_utc),
            audit={
                "entry": {
                    "reference_price_usd": position.entry_reference_price,
                    "fill_price_usd": position.entry_fill_price,
                    "quote_price_impact_bps": position.entry_slippage_bps,
                    **position.metadata,
                },
                "exit": {
                    "quoted_sol_out": quoted_sol_out,
                    "sol_usd": sol_usd,
                    "quote_price_impact_bps": actual_price_impact_bps,
                    **(metadata or {}),
                },
            },
        )

    def write_off(
        self,
        *,
        position: Position,
        reason: str,
        metadata: dict | None = None,
    ) -> ClosedTrade:
        """Close a PAPER position at zero when no executable exit exists.

        This is deliberately PAPER accounting only.  It is used by ExitGuard to
        prevent a dead/unsellable token from occupying an open-position slot
        forever.  A provider outage alone must never call this method.
        """
        closed_utc = now_utc()
        return ClosedTrade(
            position_id=position.position_id,
            mint=position.mint,
            symbol=position.symbol,
            opened_utc=position.opened_utc,
            closed_utc=closed_utc,
            opened_local=position.opened_local,
            closed_local=to_local(closed_utc),
            quantity=position.quantity,
            entry_fill_price=position.entry_fill_price,
            exit_reference_price=0.0,
            exit_fill_price=0.0,
            gross_exit_usd=0.0,
            exit_protocol_fee_usd=0.0,
            exit_network_fee_usd=0.0,
            exit_priority_fee_usd=0.0,
            net_exit_usd=0.0,
            total_entry_cost_usd=position.wallet_budget_usd,
            pnl_usd=-position.wallet_budget_usd,
            return_pct=-100.0,
            exit_slippage_bps=0.0,
            exit_reason=reason,
            hold_ms=self._hold_ms(position, closed_utc),
            audit={
                "entry": {
                    "reference_price_usd": position.entry_reference_price,
                    "fill_price_usd": position.entry_fill_price,
                    "quote_price_impact_bps": position.entry_slippage_bps,
                    **position.metadata,
                },
                "exit": {
                    "write_off": True,
                    **(metadata or {}),
                },
            },
        )
