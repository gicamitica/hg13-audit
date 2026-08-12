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

    RugGuard proves sellability at entry. ExitGuard then protects the open
    position against delayed rugs, liquidity deterioration, stalled winners and
    losers that remain continuously below breakeven.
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
        age_seconds = max(0.0, (now - position.opened_utc).total_seconds())
        in_fast_window = age_seconds <= settings.exit_guard_fast_window_seconds

        # Exact absolute peak for trailing protection.
        previous_peak_raw = meta.get("exit_guard_peak_return_pct")
        has_previous_peak = isinstance(previous_peak_raw, (int, float))
        previous_peak = float(previous_peak_raw) if has_previous_peak else return_pct
        peak_return_pct = max(previous_peak, return_pct)
        meta["exit_guard_peak_return_pct"] = peak_return_pct

        profit_stall_seconds = 0.0
        loss_stall_seconds = 0.0

        if return_pct > 0:
            # Leaving loss disarms the continuous-loss timer completely.
            meta.pop("exit_guard_loss_started_utc", None)
            meta["exit_guard_loss_stall_seconds"] = 0.0

            # Tiny quote noise must not keep a winner alive forever. Reset the
            # profit-stall timer only after a meaningful gain over the last reset
            # peak; the exact peak above still updates for trailing protection.
            last_profit_peak_raw = meta.get("exit_guard_last_profit_peak_utc")
            reset_peak_raw = meta.get("exit_guard_profit_reset_peak_pct")
            has_reset_peak = isinstance(reset_peak_raw, (int, float))
            reset_peak = float(reset_peak_raw) if has_reset_peak else return_pct
            meaningful_new_peak = (
                not has_reset_peak
                or return_pct
                >= reset_peak + settings.exit_guard_profit_peak_reset_min_pct
            )

            if meaningful_new_peak or not last_profit_peak_raw:
                meta["exit_guard_last_profit_peak_utc"] = now.isoformat(
                    timespec="milliseconds"
                )
                meta["exit_guard_profit_reset_peak_pct"] = return_pct
            else:
                try:
                    last_profit_peak = datetime.fromisoformat(str(last_profit_peak_raw))
                    profit_stall_seconds = max(
                        0.0, (now - last_profit_peak).total_seconds()
                    )
                except (TypeError, ValueError):
                    meta["exit_guard_last_profit_peak_utc"] = now.isoformat(
                        timespec="milliseconds"
                    )
                    meta["exit_guard_profit_reset_peak_pct"] = return_pct
                    profit_stall_seconds = 0.0

            meta["exit_guard_profit_stall_seconds"] = profit_stall_seconds
            meta["exit_guard_status"] = (
                f"PROFIT STALL {profit_stall_seconds:.0f}/"
                f"{settings.exit_guard_profit_stall_seconds:.0f}s"
            )

        elif return_pct < 0:
            # Leaving profit disarms the winner-stall timer. A fresh profit run
            # must establish a new meaningful peak before receiving another 30s.
            meta.pop("exit_guard_last_profit_peak_utc", None)
            meta.pop("exit_guard_profit_reset_peak_pct", None)
            meta["exit_guard_profit_stall_seconds"] = 0.0

            # LOSS STALL measures continuous time below breakeven. Improvement
            # while still negative does NOT reset it; only returning to >=0 does.
            loss_started_raw = meta.get("exit_guard_loss_started_utc")
            if not loss_started_raw:
                meta["exit_guard_loss_started_utc"] = now.isoformat(
                    timespec="milliseconds"
                )
            else:
                try:
                    loss_started = datetime.fromisoformat(str(loss_started_raw))
                    loss_stall_seconds = max(0.0, (now - loss_started).total_seconds())
                except (TypeError, ValueError):
                    meta["exit_guard_loss_started_utc"] = now.isoformat(
                        timespec="milliseconds"
                    )
                    loss_stall_seconds = 0.0

            meta["exit_guard_loss_stall_seconds"] = loss_stall_seconds
            meta["exit_guard_status"] = (
                f"LOSS STALL {loss_stall_seconds:.0f}/"
                f"{settings.exit_guard_loss_stall_seconds:.0f}s"
            )

        else:
            # Exactly flat is neither a winning nor losing run.
            meta.pop("exit_guard_last_profit_peak_utc", None)
            meta.pop("exit_guard_profit_reset_peak_pct", None)
            meta.pop("exit_guard_loss_started_utc", None)
            meta["exit_guard_profit_stall_seconds"] = 0.0
            meta["exit_guard_loss_stall_seconds"] = 0.0
            meta["exit_guard_status"] = "ARMED · FLAT"

        confirmations = int(meta.get("exit_guard_hard_stop_confirmations") or 0)
        if return_pct <= -settings.exit_guard_hard_stop_pct:
            confirmations += 1
        else:
            confirmations = 0
        meta["exit_guard_hard_stop_confirmations"] = confirmations

        # Fastest emergency rules take precedence over timers.
        if return_pct <= -settings.exit_guard_dead_return_pct:
            reason = f"EXIT GUARD DEAD {return_pct:+.2f}%"
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        # First-minute liquidity cliff. This is deliberately stricter than the
        # normal 15% impact rule and only applies after a position already exists.
        if (
            in_fast_window
            and sell_impact_pct > settings.exit_guard_early_max_sell_impact_pct
        ):
            reason = (
                f"EXIT GUARD EARLY LIQUIDITY: SELL impact {sell_impact_pct:.2f}% > "
                f"{settings.exit_guard_early_max_sell_impact_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        if sell_impact_pct > settings.exit_guard_max_sell_impact_pct:
            reason = (
                f"EXIT GUARD LIQUIDITY: SELL impact {sell_impact_pct:.2f}% > "
                f"{settings.exit_guard_max_sell_impact_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        if confirmations >= settings.exit_guard_hard_stop_confirmations:
            reason = (
                f"EXIT GUARD HARD STOP {return_pct:+.2f}% "
                f"x{confirmations}"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        # Early anti-rug trailing uses absolute percentage-point drawdown from
        # the best executable return. It is active only during the first minute.
        early_drawdown_pp = peak_return_pct - return_pct
        if (
            in_fast_window
            and peak_return_pct >= settings.exit_guard_early_trailing_activation_pct
            and early_drawdown_pp >= settings.exit_guard_early_trailing_drawdown_pp
        ):
            reason = (
                f"EXIT GUARD EARLY TRAIL: peak {peak_return_pct:+.2f}% "
                f"drawdown {early_drawdown_pp:.2f}pp"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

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
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        if (
            peak_return_pct >= settings.exit_guard_trailing_activation_pct
            and drawdown_from_peak_pct <= -settings.exit_guard_trailing_drawdown_pct
        ):
            reason = (
                f"EXIT GUARD TRAIL: peak {peak_return_pct:+.2f}% "
                f"drawdown {drawdown_from_peak_pct:.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        if (
            return_pct > 0
            and profit_stall_seconds >= settings.exit_guard_profit_stall_seconds
        ):
            reason = (
                f"EXIT GUARD PROFIT STALL {profit_stall_seconds:.0f}s: "
                f"return {return_pct:+.2f}%, peak {peak_return_pct:+.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        if (
            return_pct < 0
            and loss_stall_seconds >= settings.exit_guard_loss_stall_seconds
        ):
            reason = (
                f"EXIT GUARD LOSS STALL {loss_stall_seconds:.0f}s: "
                f"return {return_pct:+.2f}%"
            )
            meta["exit_guard_status"] = reason
            return ExitGuardDecision(reason, peak_return_pct, confirmations)

        return ExitGuardDecision(
            reason=None,
            peak_return_pct=peak_return_pct,
            hard_stop_confirmations=confirmations,
        )
