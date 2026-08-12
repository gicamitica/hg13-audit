from datetime import datetime, timedelta, timezone

from pumpburst.config import settings
from pumpburst.migration_exit_guard import MigrationExitGuard
from pumpburst.models import Position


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
    assert "BIG-WINNER" in pullback.reason


def test_profit_stall_exits_after_30_seconds_without_new_peak(monkeypatch):
    monkeypatch.setattr(settings, "exit_guard_profit_stall_seconds", 30.0)
    monkeypatch.setattr(settings, "exit_guard_profit_peak_reset_min_pct", 1.0)
    p = position()
    guard = MigrationExitGuard()
    t0 = datetime(2026, 8, 12, 4, 0, 0, tzinfo=timezone.utc)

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
