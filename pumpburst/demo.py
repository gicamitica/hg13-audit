from __future__ import annotations

from datetime import timedelta

from .models import Decision, LaunchView
from .state import RuntimeState
from .timeutil import now_utc, to_local


def seed_demo(state: RuntimeState) -> None:
    now = now_utc()
    rows = [
        LaunchView(
            mint="demo-burst",
            symbol="BURST",
            name="Burst Demo",
            launch_utc=now - timedelta(seconds=7),
            launch_local=to_local(now - timedelta(seconds=7)),
            age_ms=7_200,
            price_change_pct=12.8,
            trades_per_sec=4.6,
            buy_sol_per_sec=0.74,
            sell_sol_per_sec=0.19,
            net_flow_sol_per_sec=0.55,
            price_velocity_pct_s=1.78,
            price_acceleration_pct_s2=0.31,
            decision=Decision.SELECT,
            reason="burst: move +12.8%, 4.6 tx/s, net +0.550 SOL/s, accel +0.310%/s²",
        ),
        LaunchView(
            mint="demo-watch",
            symbol="BEEP",
            name="Beep Demo",
            launch_utc=now - timedelta(seconds=4),
            launch_local=to_local(now - timedelta(seconds=4)),
            age_ms=4_100,
            price_change_pct=2.1,
            trades_per_sec=1.9,
            buy_sol_per_sec=0.21,
            sell_sol_per_sec=0.08,
            net_flow_sol_per_sec=0.13,
            price_velocity_pct_s=0.51,
            price_acceleration_pct_s2=0.01,
            decision=Decision.WATCH,
            reason="move +2.1% < 3.0%; accel +0.010%/s² < 0.020",
        ),
        LaunchView(
            mint="demo-reject",
            symbol="FLAT",
            name="Flat Demo",
            launch_utc=now - timedelta(seconds=16),
            launch_local=to_local(now - timedelta(seconds=16)),
            age_ms=16_200,
            price_change_pct=-3.4,
            trades_per_sec=0.5,
            buy_sol_per_sec=0.03,
            sell_sol_per_sec=0.10,
            net_flow_sol_per_sec=-0.07,
            price_velocity_pct_s=-0.21,
            price_acceleration_pct_s2=-0.08,
            decision=Decision.REJECT,
            reason="move -3.4% < 3.0%; trades 0.5/s < 1.5/s; net flow -0.070 SOL/s < 0.050",
        ),
    ]
    for row in rows:
        state.upsert_launch(row)
