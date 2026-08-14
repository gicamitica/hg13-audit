from types import SimpleNamespace

from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import MomentumResult
from pumpburst.runtime import PendingEntry, TokenContext
from pumpburst.sniper_runtime import SniperBurstRuntime, SniperPumpLogsListener
from pumpburst.timeutil import now_utc


def momentum(decision=Decision.SELECT, state=MomentumState.CONTINUE):
    return MomentumResult(
        decision=decision,
        state=state,
        reason="burst",
        price_change_pct=5.0,
        trades_per_sec=4.0,
        buy_sol_per_sec=0.5,
        sell_sol_per_sec=0.1,
        net_flow_sol_per_sec=0.4,
        price_velocity_pct_s=3.0,
        price_acceleration_pct_s2=1.0,
    )


def context(target=1100):
    return TokenContext(
        mint="mint",
        symbol="TEST",
        name="Test",
        launch_utc=now_utc(),
        launch_mono_ms=0,
        pending_entry=PendingEntry(
            signal_mono_ms=1000,
            target_mono_ms=target,
            signal_price_sol=1.0,
            signal_reason="burst",
        ),
        latest_momentum=momentum(),
    )


def test_sniper_entry_becomes_ready_without_an_extra_market_tick():
    ctx = context()
    assert SniperBurstRuntime._entry_ready(ctx, 1099) is False
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is True


def test_sniper_entry_rejects_reversal_at_latency_boundary():
    ctx = context()
    ctx.latest_momentum = momentum(state=MomentumState.REVERSAL)
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is False


def test_sniper_entry_is_not_ready_after_position_is_traded():
    ctx = context()
    ctx.traded = True
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is False


def test_sniper_entry_cannot_execute_at_or_after_four_second_deadline():
    ctx = context(target=3900)
    assert SniperBurstRuntime._entry_ready(ctx, 3999) is True
    assert SniperBurstRuntime._entry_ready(ctx, 4000) is False
    assert SniperBurstRuntime._entry_ready(ctx, 4100) is False


def test_sniper_deadline_comes_from_burst_engine():
    ctx = context()
    ctx.engine.max_age_ms = 2500
    assert SniperBurstRuntime._sniper_window_expired(ctx, 2499) is False
    assert SniperBurstRuntime._sniper_window_expired(ctx, 2500) is True


def test_sniper_watchdog_runs_at_ten_milliseconds():
    assert SniperBurstRuntime.WATCHDOG_INTERVAL_SECONDS == 0.01


def test_sniper_uses_processed_logs():
    assert SniperPumpLogsListener.COMMITMENT == "processed"


def test_sniper_scalp_policy_is_short_and_profit_first():
    assert SniperBurstRuntime.EXIT_LATENCY_MS == 25
    assert SniperBurstRuntime.TAKE_PROFIT_PCT == 10.0
    assert SniperBurstRuntime.TRAILING_ACTIVATION_PCT == 8.0
    assert SniperBurstRuntime.TRAILING_DRAWDOWN_PCT == 2.5
    assert SniperBurstRuntime.MAX_HOLD_SECONDS == 5.0


def test_take_profit_does_not_fire_below_target():
    assert SniperBurstRuntime._take_profit_reason(100.0, 109.99) is None


def test_take_profit_fires_at_target():
    assert SniperBurstRuntime._take_profit_reason(100.0, 110.0) == "take profit +10.00%"


def test_restart_recovery_restores_persisted_curve_state():
    position = SimpleNamespace(
        metadata={
            "entry_price_sol": 0.00000123,
            "virtual_sol_reserves": 31_000_000_000,
            "virtual_token_reserves": 900_000_000_000_000,
        }
    )
    assert SniperBurstRuntime._restored_curve_state(position) == (
        31_000_000_000,
        900_000_000_000_000,
        0.00000123,
    )


def test_restart_recovery_prefers_newer_persisted_curve_mark():
    position = SimpleNamespace(
        metadata={
            "entry_price_sol": 1.0,
            "virtual_sol_reserves": 10,
            "virtual_token_reserves": 20,
            "last_price_sol": 2.0,
            "last_virtual_sol_reserves": 30,
            "last_virtual_token_reserves": 40,
        }
    )
    assert SniperBurstRuntime._restored_curve_state(position) == (30, 40, 2.0)
