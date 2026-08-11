from __future__ import annotations

from abc import ABC, abstractmethod

from pumpburst.models import ClosedTrade, Position


class ExecutionEngine(ABC):
    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError
