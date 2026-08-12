from datetime import datetime, timedelta, timezone

from pumpburst.config import settings
from pumpburst.migration_exit_guard import MigrationExitGuard
from pumpburst.models import Position
from pumpburst.safe_migration_runtime import SafeMigrationRuntime


def position() -> Position:
    now = datetime.now(timezone.utc)
    return Position(
        position_id="p1",
        mint="mint",
        symbol="TEST",
        opened_utc=now,
        opened_local=now,
        entry_reference_price=1.0,
        entry_fill_price=1.0,
        quantity=1.0,
        wallet_budget_usd=4.0,
        traded_notional_usd=4.0,
        protocol_fee_usd=0.0,
        network_fee_usd=0.0,
        priority_fee_usd=0.0,
        entry_slippage_bps=0.0,
        latency_ms=0,
        metadata={},
    )


def test_dead_rug_exits_immediately():
    p = position()
    decision = MigrationExitGuard().evaluate(
        position=p,
        return_pct=-90.0,
        sell_impact_pct=1.0,
    )
    assert decision.reason is not None
    assert "DEAD" in decision.reason


def test_hard_stop_requires_confirmation():
    p = position()
    guard = MigrationExitGuard()
    first = guard.evaluate(position=p, return_pct=-35.0, sell_impact_pct=1.0)
    second = guard.evaluate(position=p, return_pct=-36.0, sell_impact_pct=1.0)
    assert first.reason is None
    assert second.reason is not None
    assert "HARD STOP" in second.reason


def test_liquidity_collapse_exits_even_without_price_stop():
    p = position()
    decision = MigrationExitGuard().evaluate(
        position=p,
        return_pct=-5.0,
        sell_impact_pct=25.0,
    )
    assert decision.reason is not None
    assert "LIQUIDITY" in decision.reason


def test_big_winner_trailing_protects_peak():
    p = position()
    guard = MigrationExitGuard()
    high = guard.evaluate(position=p, return_pct=150.0, sell_impact_pct=1.0)
    pullback = guard.evaluate(position=p, return_pct=110.0, sell_impact_pct=1.0)
    assert high.reason is None
    assert pullback.reason is not None
    assert "TRAIL" in pullback.reason


def test_profit_stall_exits_after_30_seconds_without_new_peak(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_profit_stall_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_profit_peak_reset_min_pct", 1.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    first = guard.evaluate(position=p, return_pct=20.0, sell_impact_pct=1.0, now=t0)
    before = guard.evaluate(
        position=p,
        return_pct=19.5,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=29),
    )
    stalled = guard.evaluate(
        position=p,
        return_pct=19.5,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=30),
    )

    assert first.reason is None
    assert before.reason is None
    assert stalled.reason is not None
    assert "PROFIT STALL" in stalled.reason
    assert p.metadata["exit_guard_profit_stall_seconds"] == 30.0


def test_meaningful_profit_peak_resets_stall_timer(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_profit_stall_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_profit_peak_reset_min_pct", 1.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(position=p, return_pct=10.0, sell_impact_pct=1.0, now=t0)
    new_peak = guard.evaluate(
        position=p,
        return_pct=12.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=20),
    )
    still_moving = guard.evaluate(
        position=p,
        return_pct=11.8,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=49),
    )
    stalled = guard.evaluate(
        position=p,
        return_pct=11.8,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=50),
    )

    assert new_peak.reason is None
    assert still_moving.reason is None
    assert stalled.reason is not None
    assert "PROFIT STALL" in stalled.reason


def test_micro_peak_does_not_reset_stall_timer(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_profit_stall_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_profit_peak_reset_min_pct", 1.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(position=p, return_pct=20.0, sell_impact_pct=1.0, now=t0)
    micro_peak = guard.evaluate(
        position=p,
        return_pct=20.2,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=20),
    )
    stalled = guard.evaluate(
        position=p,
        return_pct=20.2,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=30),
    )

    assert micro_peak.reason is None
    assert p.metadata["exit_guard_peak_return_pct"] == 20.2
    assert stalled.reason is not None
    assert "PROFIT STALL" in stalled.reason


def test_loss_stall_exits_after_30_seconds_continuously_below_zero(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_loss_stall_seconds", 30.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    first = guard.evaluate(position=p, return_pct=-2.0, sell_impact_pct=1.0, now=t0)
    before = guard.evaluate(
        position=p,
        return_pct=-1.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=29),
    )
    stalled = guard.evaluate(
        position=p,
        return_pct=-0.5,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=30),
    )

    assert first.reason is None
    assert before.reason is None
    assert stalled.reason is not None
    assert "LOSS STALL" in stalled.reason
    assert p.metadata["exit_guard_loss_stall_seconds"] == 30.0


def test_loss_improvement_while_still_negative_does_not_reset_timer(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_loss_stall_seconds", 30.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(position=p, return_pct=-12.0, sell_impact_pct=1.0, now=t0)
    improving = guard.evaluate(
        position=p,
        return_pct=-1.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=20),
    )
    stalled = guard.evaluate(
        position=p,
        return_pct=-0.1,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=30),
    )

    assert improving.reason is None
    assert stalled.reason is not None
    assert "LOSS STALL" in stalled.reason


def test_loss_stall_resets_after_recovery_to_profit(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_loss_stall_seconds", 30.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(position=p, return_pct=-5.0, sell_impact_pct=1.0, now=t0)
    recovery = guard.evaluate(
        position=p,
        return_pct=1.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=20),
    )
    new_loss = guard.evaluate(
        position=p,
        return_pct=-1.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=40),
    )

    assert recovery.reason is None
    assert new_loss.reason is None
    assert p.metadata["exit_guard_loss_stall_seconds"] == 0.0
    assert p.metadata["exit_guard_status"] == "LOSS STALL 0/30s"


def test_profit_stall_disarms_when_position_leaves_profit(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_profit_stall_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_profit_peak_reset_min_pct", 1.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(position=p, return_pct=5.0, sell_impact_pct=1.0, now=t0)
    loss = guard.evaluate(
        position=p,
        return_pct=-1.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=25),
    )
    back_to_profit = guard.evaluate(
        position=p,
        return_pct=2.0,
        sell_impact_pct=1.0,
        now=t0 + timedelta(seconds=40),
    )

    assert loss.reason is None
    assert back_to_profit.reason is None
    assert p.metadata["exit_guard_profit_stall_seconds"] == 0.0
    assert p.metadata["exit_guard_loss_stall_seconds"] == 0.0


def test_early_trailing_exits_after_eight_percent_peak_and_five_pp_drop(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_early_trailing_activation_pct", 8.0)
    monkeypatch.setattr(settings, "exit_guard_early_trailing_drawdown_pp", 5.0)
    monkeypatch.setattr(settings, "exit_guard_fast_window_seconds", 60.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 13, 15, 51, tzinfo=timezone.utc)
    p.opened_utc = t0

    peak = guard.evaluate(
        position=p, return_pct=11.24, sell_impact_pct=0.1, now=t0 + timedelta(seconds=12)
    )
    pullback = guard.evaluate(
        position=p, return_pct=6.20, sell_impact_pct=0.2, now=t0 + timedelta(seconds=14)
    )

    assert peak.reason is None
    assert pullback.reason is not None
    assert "EARLY TRAIL" in pullback.reason


def test_early_liquidity_cliff_exits_above_five_percent_sell_impact(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_early_max_sell_impact_pct", 5.0)
    monkeypatch.setattr(settings, "exit_guard_fast_window_seconds", 60.0)
    p = position()
    t0 = datetime(2026, 8, 12, 13, 15, 51, tzinfo=timezone.utc)
    p.opened_utc = t0

    decision = MigrationExitGuard().evaluate(
        position=p,
        return_pct=3.0,
        sell_impact_pct=5.1,
        now=t0 + timedelta(seconds=18),
    )

    assert decision.reason is not None
    assert "EARLY LIQUIDITY" in decision.reason


def test_early_rules_stop_after_first_minute_but_normal_guard_remains(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_fast_window_seconds", 60.0)
    monkeypatch.setattr(settings, "exit_guard_early_max_sell_impact_pct", 5.0)
    monkeypatch.setattr(settings, "exit_guard_early_trailing_activation_pct", 8.0)
    monkeypatch.setattr(settings, "exit_guard_early_trailing_drawdown_pp", 5.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 13, 15, 51, tzinfo=timezone.utc)
    p.opened_utc = t0

    guard.evaluate(
        position=p, return_pct=10.0, sell_impact_pct=1.0, now=t0 + timedelta(seconds=10)
    )
    after_window = guard.evaluate(
        position=p, return_pct=4.0, sell_impact_pct=6.0, now=t0 + timedelta(seconds=61)
    )

    assert after_window.reason is not None
    assert "PROFIT STALL" in after_window.reason
    assert "EARLY" not in after_window.reason


def test_post_buy_monitor_cadence_is_one_two_then_normal(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_fastest_window_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_fast_window_seconds", 60.0)
    monkeypatch.setattr(settings, "exit_guard_fastest_interval_seconds", 1.0)
    monkeypatch.setattr(settings, "exit_guard_fast_interval_seconds", 2.0)
    monkeypatch.setattr(settings, "monitor_interval_seconds", 5.0)
    p = position()
    t0 = datetime(2026, 8, 12, 13, 15, 51, tzinfo=timezone.utc)
    p.opened_utc = t0

    assert SafeMigrationRuntime._post_buy_monitor_interval(p, t0 + timedelta(seconds=10)) == 1.0
    assert SafeMigrationRuntime._post_buy_monitor_interval(p, t0 + timedelta(seconds=40)) == 2.0
    assert SafeMigrationRuntime._post_buy_monitor_interval(p, t0 + timedelta(seconds=61)) == 5.0
