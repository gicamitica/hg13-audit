from __future__ import annotations

from pumpburst.models import ClosedTrade, Position

from .base import ExecutionEngine


class LiveExecutor(ExecutionEngine):
    """Plug-compatible LIVE executor placeholder.

    It intentionally refuses all writes until the Solana/Pump.fun transaction
    path and wallet safeguards are implemented and explicitly enabled.
    """

    def open_position(self, **kwargs) -> Position:
        raise RuntimeError("LIVE execution is not enabled in bootstrap")

    def close_position(self, **kwargs) -> ClosedTrade:
        raise RuntimeError("LIVE execution is not enabled in bootstrap")
