from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

from .config import settings
from .models import Decision, MomentumState


@dataclass(slots=True)
class MarketSample:
    elapsed_ms: int
    price: float
    trades_total: int
    buy_sol_total: float
    sell_sol_total: float


@dataclass(slots=True)
class MomentumResult:
    decision: Decision
    state: MomentumState
    reason: str
    price_change_pct: float
    trades_per_sec: float
    buy_sol_per_sec: float
    sell_sol_per_sec: float
    net_flow_sol_per_sec: float
    price_velocity_pct_s: float
    price_acceleration_pct_s2: float


class BurstEngine:
    """Launch momentum detector for the first few seconds of a Pump launch."""

    def __init__(
        self,
        *,
        min_age_ms: int = 1_000,
        max_age_ms: int = 4_000,
        min_samples: int = 4,
        min_price_change_pct: float = 3.0,
        min_trades_per_sec: float = 1.5,
        min_net_flow_sol_per_sec: float = 0.05,
        min_acceleration_pct_s2: float = 0.02,
        min_buy_sell_ratio: float | None = None,
        confirmations_required: int | None = None,
    ) -> None:
        self.min_age_ms = min_age_ms
        self.max_age_ms = max_age_ms
        self.min_samples = min_samples
        self.min_price_change_pct = min_price_change_pct
        self.min_trades_per_sec = min_trades_per_sec
        self.min_net_flow_sol_per_sec = min_net_flow_sol_per_sec
        self.min_acceleration_pct_s2 = min_acceleration_pct_s2
        self.min_buy_sell_ratio = (
            settings.min_buy_sell_ratio if min_buy_sell_ratio is None else min_buy_sell_ratio
        )
        self.confirmations_required = (
            settings.entry_confirmations_required
            if confirmations_required is None
            else confirmations_required
        )
        self.samples: deque[MarketSample] = deque(maxlen=64)
        self._qualifying_streak = 0

    @staticmethod
    def _pct_change(start: float, end: float) -> float:
        return ((end / start) - 1) * 100 if start > 0 else 0.0

    @staticmethod
    def _buy_sell_ratio(buy_rate: float, sell_rate: float) -> float:
        if sell_rate <= 1e-12:
            return math.inf if buy_rate > 0 else 0.0
        return buy_rate / sell_rate

    def add(self, sample: MarketSample) -> MomentumResult:
        self.samples.append(sample)
        if len(self.samples) < 2:
            self._qualifying_streak = 0
            return self._result(Decision.WATCH, MomentumState.BUILDING, "collecting first samples")

        first = self.samples[0]
        last = self.samples[-1]
        duration_s = max((last.elapsed_ms - first.elapsed_ms) / 1000, 0.001)
        price_change = self._pct_change(first.price, last.price)
        trades_per_sec = max(last.trades_total - first.trades_total, 0) / duration_s
        buy_rate = max(last.buy_sol_total - first.buy_sol_total, 0.0) / duration_s
        sell_rate = max(last.sell_sol_total - first.sell_sol_total, 0.0) / duration_s
        net_flow = buy_rate - sell_rate
        buy_sell_ratio = self._buy_sell_ratio(buy_rate, sell_rate)
        velocity = price_change / duration_s

        # Three samples are sufficient to measure acceleration: Create -> trade 1
        # gives the first segment velocity and trade 1 -> trade 2 gives the second.
        # This keeps launch entry early instead of waiting for a third post-Create trade.
        acceleration = 0.0
        if len(self.samples) >= 3:
            mid = self.samples[len(self.samples) // 2]
            left_s = max((mid.elapsed_ms - first.elapsed_ms) / 1000, 0.001)
            right_s = max((last.elapsed_ms - mid.elapsed_ms) / 1000, 0.001)
            left_velocity = self._pct_change(first.price, mid.price) / left_s
            right_velocity = self._pct_change(mid.price, last.price) / right_s
            acceleration = (right_velocity - left_velocity) / max(right_s, 0.001)

        metrics = dict(
            price_change_pct=price_change,
            trades_per_sec=trades_per_sec,
            buy_sol_per_sec=buy_rate,
            sell_sol_per_sec=sell_rate,
            net_flow_sol_per_sec=net_flow,
            price_velocity_pct_s=velocity,
            price_acceleration_pct_s2=acceleration,
        )

        if last.elapsed_ms > self.max_age_ms:
            self._qualifying_streak = 0
            return MomentumResult(
                Decision.REJECT,
                MomentumState.EXHAUSTING if velocity >= 0 else MomentumState.REVERSAL,
                f"sniper window expired: {last.elapsed_ms/1000:.1f}s > {self.max_age_ms/1000:.1f}s",
                **metrics,
            )

        if last.elapsed_ms < self.min_age_ms or len(self.samples) < self.min_samples:
            self._qualifying_streak = 0
            return MomentumResult(
                Decision.WATCH,
                MomentumState.BUILDING,
                f"collecting: age={last.elapsed_ms/1000:.1f}s samples={len(self.samples)}",
                **metrics,
            )

        failures: list[str] = []
        if price_change < self.min_price_change_pct:
            failures.append(f"move {price_change:+.1f}% < {self.min_price_change_pct:.1f}%")
        if trades_per_sec < self.min_trades_per_sec:
            failures.append(f"trades {trades_per_sec:.1f}/s < {self.min_trades_per_sec:.1f}/s")
        if net_flow < self.min_net_flow_sol_per_sec:
            failures.append(f"net flow {net_flow:+.3f} SOL/s < {self.min_net_flow_sol_per_sec:.3f}")
        if buy_sell_ratio < self.min_buy_sell_ratio:
            failures.append(f"buy/sell {buy_sell_ratio:.2f}x < {self.min_buy_sell_ratio:.2f}x")
        if acceleration < self.min_acceleration_pct_s2:
            failures.append(f"accel {acceleration:+.3f}%/s² < {self.min_acceleration_pct_s2:.3f}")

        if not failures:
            self._qualifying_streak += 1
            burst_text = (
                f"move {price_change:+.1f}%, {trades_per_sec:.1f} tx/s, "
                f"buy/sell {buy_sell_ratio:.2f}x, net {net_flow:+.3f} SOL/s, "
                f"accel {acceleration:+.3f}%/s²"
            )
            if self._qualifying_streak < self.confirmations_required:
                return MomentumResult(
                    Decision.WATCH,
                    MomentumState.CONTINUE,
                    f"confirm burst {self._qualifying_streak}/{self.confirmations_required}: {burst_text}",
                    **metrics,
                )
            return MomentumResult(
                Decision.SELECT,
                MomentumState.CONTINUE,
                f"burst confirmed {self._qualifying_streak}/{self.confirmations_required}: {burst_text}",
                **metrics,
            )

        self._qualifying_streak = 0
        return MomentumResult(
            Decision.WATCH,
            MomentumState.BUILDING if acceleration >= 0 else MomentumState.EXHAUSTING,
            "; ".join(failures[:3]),
            **metrics,
        )

    def _result(self, decision: Decision, state: MomentumState, reason: str) -> MomentumResult:
        return MomentumResult(
            decision=decision,
            state=state,
            reason=reason,
            price_change_pct=0.0,
            trades_per_sec=0.0,
            buy_sol_per_sec=0.0,
            sell_sol_per_sec=0.0,
            net_flow_sol_per_sec=0.0,
            price_velocity_pct_s=0.0,
            price_acceleration_pct_s2=0.0,
        )
