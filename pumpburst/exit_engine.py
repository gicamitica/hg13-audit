from __future__ import annotations

from dataclasses import dataclass

from .config import settings
from .models import MomentumState, Position
from .momentum import MomentumResult


@dataclass(slots=True)
class ExitTracker:
    peak_price_usd: float
    negative_confirmations: int = 0


class ExitEngine:
    """Deterministic fast exit logic; no AI is allowed in this loop."""

    def evaluate(
        self,
        *,
        position: Position,
        current_price_usd: float,
        momentum: MomentumResult | None,
        hold_seconds: float,
        tracker: ExitTracker,
    ) -> str | None:
        if current_price_usd <= 0:
            return None

        tracker.peak_price_usd = max(tracker.peak_price_usd, current_price_usd)
        entry = position.entry_fill_price
        mark_return_pct = ((current_price_usd / entry) - 1) * 100
        peak_gain_pct = ((tracker.peak_price_usd / entry) - 1) * 100
        drawdown_from_peak_pct = ((current_price_usd / tracker.peak_price_usd) - 1) * 100

        if mark_return_pct <= -settings.hard_stop_pct:
            return f"hard stop {mark_return_pct:+.2f}%"

        if (
            peak_gain_pct >= settings.trailing_activation_pct
            and drawdown_from_peak_pct <= -settings.trailing_drawdown_pct
        ):
            return (
                f"trailing momentum: peak {peak_gain_pct:+.2f}%, "
                f"drawdown {drawdown_from_peak_pct:.2f}%"
            )

        negative = False
        if momentum is not None:
            negative = (
                momentum.state is MomentumState.REVERSAL
                or (
                    momentum.price_velocity_pct_s < 0
                    and momentum.net_flow_sol_per_sec < 0
                )
            )
        tracker.negative_confirmations = tracker.negative_confirmations + 1 if negative else 0
        if tracker.negative_confirmations >= settings.negative_momentum_confirmations:
            return f"momentum reversal x{tracker.negative_confirmations}"

        if hold_seconds >= settings.max_hold_seconds:
            return f"max hold {hold_seconds:.1f}s"

        return None
