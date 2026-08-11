from __future__ import annotations

from uuid import uuid4

from pumpburst.config import settings
from pumpburst.models import ClosedTrade, Position
from pumpburst.timeutil import monotonic_ms, now_utc, to_local

from .base import ExecutionEngine


class PaperExecutor(ExecutionEngine):
    """Simulates wallet-level cash flows including fees and adverse fill."""

    def _fill_price(self, *, side: str, reference_price: float, slippage_bps: float) -> float:
        if reference_price <= 0:
            raise ValueError("reference_price must be > 0")
        shift = slippage_bps / 10_000
        return reference_price * (1 + shift if side == "BUY" else 1 - shift)

    def open_position(
        self,
        *,
        mint: str,
        symbol: str,
        reference_price: float,
        wallet_budget_usd: float,
        slippage_bps: float | None = None,
        latency_ms: int | None = None,
        metadata: dict | None = None,
    ) -> Position:
        slippage_bps = settings.default_buy_slippage_bps if slippage_bps is None else slippage_bps
        latency_ms = settings.default_latency_ms if latency_ms is None else latency_ms
        fixed_costs = settings.network_fee_usd + settings.priority_fee_usd
        if wallet_budget_usd <= fixed_costs:
            raise ValueError("wallet budget is too small for configured fixed costs")

        fee_rate = settings.protocol_fee_pct / 100
        traded_notional = (wallet_budget_usd - fixed_costs) / (1 + fee_rate)
        protocol_fee = traded_notional * fee_rate
        fill_price = self._fill_price(side="BUY", reference_price=reference_price, slippage_bps=slippage_bps)
        quantity = traded_notional / fill_price
        opened_utc = now_utc()

        return Position(
            position_id=uuid4().hex,
            mint=mint,
            symbol=symbol,
            opened_utc=opened_utc,
            opened_local=to_local(opened_utc),
            entry_reference_price=reference_price,
            entry_fill_price=fill_price,
            quantity=quantity,
            wallet_budget_usd=wallet_budget_usd,
            traded_notional_usd=traded_notional,
            protocol_fee_usd=protocol_fee,
            network_fee_usd=settings.network_fee_usd,
            priority_fee_usd=settings.priority_fee_usd,
            entry_slippage_bps=slippage_bps,
            latency_ms=latency_ms,
            metadata={**(metadata or {}), "opened_monotonic_ms": monotonic_ms()},
        )

    def close_position(
        self,
        *,
        position: Position,
        reference_price: float,
        exit_reason: str,
        slippage_bps: float | None = None,
        latency_ms: int | None = None,
        metadata: dict | None = None,
    ) -> ClosedTrade:
        slippage_bps = settings.default_sell_slippage_bps if slippage_bps is None else slippage_bps
        latency_ms = settings.default_latency_ms if latency_ms is None else latency_ms
        fill_price = self._fill_price(side="SELL", reference_price=reference_price, slippage_bps=slippage_bps)
        gross_exit = position.quantity * fill_price
        fee_rate = settings.protocol_fee_pct / 100
        protocol_fee = gross_exit * fee_rate
        net_exit = gross_exit - protocol_fee - settings.network_fee_usd - settings.priority_fee_usd
        pnl = net_exit - position.wallet_budget_usd
        return_pct = (pnl / position.wallet_budget_usd) * 100
        closed_utc = now_utc()

        current_mono = monotonic_ms()
        opened_mono = position.metadata.get("opened_monotonic_ms")
        if isinstance(opened_mono, (int, float)) and 0 <= opened_mono <= current_mono:
            hold_ms = max(0, int(current_mono - opened_mono))
        else:
            hold_ms = max(0, int((closed_utc - position.opened_utc).total_seconds() * 1000))

        audit = {
            "entry": {
                "reference_price_usd": position.entry_reference_price,
                "fill_price_usd": position.entry_fill_price,
                "curve_impact_bps": position.entry_slippage_bps,
                "latency_ms": position.latency_ms,
                "protocol_fee_usd": position.protocol_fee_usd,
                "network_fee_usd": position.network_fee_usd,
                "priority_fee_usd": position.priority_fee_usd,
                **position.metadata,
            },
            "exit": {
                "reference_price_usd": reference_price,
                "fill_price_usd": fill_price,
                "curve_impact_bps": slippage_bps,
                "latency_ms": latency_ms,
                "protocol_fee_usd": protocol_fee,
                "network_fee_usd": settings.network_fee_usd,
                "priority_fee_usd": settings.priority_fee_usd,
                **(metadata or {}),
            },
        }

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
            exit_reference_price=reference_price,
            exit_fill_price=fill_price,
            gross_exit_usd=gross_exit,
            exit_protocol_fee_usd=protocol_fee,
            exit_network_fee_usd=settings.network_fee_usd,
            exit_priority_fee_usd=settings.priority_fee_usd,
            net_exit_usd=net_exit,
            total_entry_cost_usd=position.wallet_budget_usd,
            pnl_usd=pnl,
            return_pct=return_pct,
            exit_slippage_bps=slippage_bps,
            exit_reason=exit_reason,
            hold_ms=hold_ms,
            audit=audit,
        )
