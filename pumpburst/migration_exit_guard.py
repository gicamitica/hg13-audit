from __future__ import annotations

from dataclasses import dataclass

from .config import settings
from .models import Position


@dataclass(slots=True, frozen=True)
class ExitGuardDecision:
    reason: str | None
    peak_return_pct: float
    hard_stop_confirmations: int


class MigrationExitGuard:
    """Deterministic post-buy protection for migration PAPER positions.

    This is intentionally quote/mark based and contains no AI.  It complements
    the pre-buy RugGuard: RugGuard proves the token is sellable at entry;
    ExitGuard reacts when price/liquidity collapses after entry.
    """

    def evaluate(
        self,
        *,
        position: Position,
        return_pct: float,
        sell_impact_pct: float,
    ) -> ExitGuardDecision:
        meta = position.metadata

        previous_peak = meta.get("exit_guard_peak_return_pct")
        peak_return_pct = max(
            float(previous_peak) if isinstance(previous_peak, (int, float)) else return_pct,
            return_pct,
        )
        meta["exit_guard_peak_return_pct"] = peak_return_pct

        confirmations = int(meta.get("exit_guard_hard_stop_confirmations") or 0)
        if return_pct <= -settings.exit_guard_hard_stop_pct:
            confirmations += 1
        else:
            confirmations = 0
        meta["exit_guard_hard_stop_confirmations"] = confirmations

        if return_pct <= -settings.exit_guard_dead_return_pct:
            return ExitGuardDecision(
                reason=f"EXIT GUARD DEAD {return_pct:+.2f}%",
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if sell_impact_pct > settings.exit_guard_max_sell_impact_pct:
            return ExitGuardDecision(
                reason=(
                    f"EXIT GUARD LIQUIDITY: SELL impact {sell_impact_pct:.2f}% > "
                    f"{settings.exit_guard_max_sell_impact_pct:.2f}%"
                ),
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if confirmations >= settings.exit_guard_hard_stop_confirmations:
            return ExitGuardDecision(
                reason=(
                    f"EXIT GUARD HARD STOP {return_pct:+.2f}% "
                    f"x{confirmations}"
                ),
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        peak_multiple = max(0.0, 1.0 + peak_return_pct / 100.0)
        current_multiple = max(0.0, 1.0 + return_pct / 100.0)
        drawdown_from_peak_pct = (
            ((current_multiple / peak_multiple) - 1.0) * 100.0
            if peak_multiple > 0
            else 0.0
        )

        if (
            peak_return_pct >= settings.exit_guard_big_winner_activation_pct
            and drawdown_from_peak_pct <= -settings.exit_guard_big_winner_drawdown_pct
        ):
            return ExitGuardDecision(
                reason=(
                    f"EXIT GUARD BIG-WINNER TRAIL: peak {peak_return_pct:+.2f}% "
                    f"drawdown {drawdown_from_peak_pct:.2f}%"
                ),
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if (
            peak_return_pct >= settings.exit_guard_trailing_activation_pct
            and drawdown_from_peak_pct <= -settings.exit_guard_trailing_drawdown_pct
        ):
            return ExitGuardDecision(
                reason=(
                    f"EXIT GUARD TRAIL: peak {peak_return_pct:+.2f}% "
                    f"drawdown {drawdown_from_peak_pct:.2f}%"
                ),
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        return ExitGuardDecision(
            reason=None,
            peak_return_pct=peak_return_pct,
            hard_stop_confirmations=confirmations,
        )
