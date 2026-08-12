from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .config import settings
from .models import Position
from .timeutil import now_utc


@dataclass(slots=True, frozen=True)
class ExitGuardDecision:
    reason: str | None
    peak_return_pct: float
    hard_stop_confirmations: int


class MigrationExitGuard:
    """Deterministic post-buy protection for migration PAPER positions.

    This is intentionally quote/mark based and contains no AI. It complements
    the pre-buy RugGuard: RugGuard proves the token is sellable at entry;
    ExitGuard reacts when price/liquidity collapses after entry and also locks
    profit when a winning position stops making new executable-quote highs.
    """

    def evaluate(
        self,
        *,
        position: Position,
        return_pct: float,
        sell_impact_pct: float,
        now: datetime | None = None,
    ) -> ExitGuardDecision:
        meta = position.metadata
        now = now or now_utc()

        previous_peak_raw = meta.get("exit_guard_peak_return_pct")
        has_previous_peak = isinstance(previous_peak_raw, (int, float))
        previous_peak = float(previous_peak_raw) if has_previous_peak else return_pct
        is_new_peak = (not has_previous_peak) or return_pct > previous_peak
        peak_return_pct = max(previous_peak, return_pct)
        meta["exit_guard_peak_return_pct"] = peak_return_pct

        # PROFIT STALL: while the executable mark remains above breakeven, the
        # timer measures time since the last new return peak. Any new peak resets
        # it. If the position leaves profit, the stall timer is disarmed/reset.
        profit_stall_seconds = 0.0
        if return_pct > 0:
            last_profit_peak_raw = meta.get("exit_guard_last_profit_peak_utc")
            if is_new_peak or not last_profit_peak_raw:
                meta["exit_guard_last_profit_peak_utc"] = now.isoformat(
                    timespec="milliseconds"
                )
            else:
                try:
                    last_profit_peak = datetime.fromisoformat(
                        str(last_profit_peak_raw)
                    )
                    profit_stall_seconds = max(
                        0.0, (now - last_profit_peak).total_seconds()
                    )
                except (TypeError, ValueError):
                    meta["exit_guard_last_profit_peak_utc"] = now.isoformat(
                        timespec="milliseconds"
                    )
                    profit_stall_seconds = 0.0
            meta["exit_guard_profit_stall_seconds"] = profit_stall_seconds
            meta["exit_guard_status"] = (
                f"PROFIT STALL {profit_stall_seconds:.0f}/"
                f"{settings.exit_guard_profit_stall_seconds:.0f}s"
            )
        else:
            meta.pop("exit_guard_last_profit_peak_utc", None)
            meta["exit_guard_profit_stall_seconds"] = 0.0
            meta["exit_guard_status"] = "ARMED"

        confirmations = int(meta.get("exit_guard_hard_stop_confirmations") or 0)
        if return_pct <= -settings.exit_guard_hard_stop_pct:
            confirmations += 1
        else:
            confirmations = 0
        meta["exit_guard_hard_stop_confirmations"] = confirmations

        if return_pct <= -settings.exit_guard_dead_return_pct:
            reason = f"EXIT GUARD DEAD {return_pct:+.2f}%"
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if sell_impact_pct > settings.exit_guard_max_sell_impact_pct:
            reason = (
                f"EXIT GUARD LIQUIDITY: SELL impact {sell_impact_pct:.2f}% > "
                f"{settings.exit_guard_max_sell_impact_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if confirmations >= settings.exit_guard_hard_stop_confirmations:
            reason = (
                f"EXIT GUARD HARD STOP {return_pct:+.2f}% "
                f"x{confirmations}"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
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
            reason = (
                f"EXIT GUARD BIG-WINNER TRAIL: peak {peak_return_pct:+.2f}% "
                f"drawdown {drawdown_from_peak_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if (
            peak_return_pct >= settings.exit_guard_trailing_activation_pct
            and drawdown_from_peak_pct <= -settings.exit_guard_trailing_drawdown_pct
        ):
            reason = (
                f"EXIT GUARD TRAIL: peak {peak_return_pct:+.2f}% "
                f"drawdown {drawdown_from_peak_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        if (
            return_pct > 0
            and profit_stall_seconds >= settings.exit_guard_profit_stall_seconds
        ):
            reason = (
                f"EXIT GUARD PROFIT STALL {profit_stall_seconds:.0f}s: "
                f"return {return_pct:+.2f}%, peak {peak_return_pct:+.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(
                reason=reason,
                peak_return_pct=peak_return_pct,
                hard_stop_confirmations=confirmations,
            )

        return ExitGuardDecision(
            reason=None,
            peak_return_pct=peak_return_pct,
            hard_stop_confirmations=confirmations,
        )
