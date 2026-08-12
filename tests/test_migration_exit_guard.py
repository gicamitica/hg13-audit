from datetime import datetime, timezone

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
