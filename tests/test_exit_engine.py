from datetime import datetime, timezone

from pumpburst.exit_engine import ExitEngine, ExitTracker
from pumpburst.models import Position


def position(entry: float = 1.0) -> Position:
    now = datetime.now(timezone.utc)
    return Position(
        position_id="p1",
        mint="mint",
        symbol="TEST",
        opened_utc=now,
        opened_local=now,
        entry_reference_price=entry,
        entry_fill_price=entry,
        quantity=50.0,
        wallet_budget_usd=50.0,
        traded_notional_usd=49.0,
        protocol_fee_usd=0.6,
        network_fee_usd=0.005,
        priority_fee_usd=0.01,
        entry_slippage_bps=10.0,
        latency_ms=500,
    )


def test_hard_stop_exits():
    engine = ExitEngine()
    pos = position()
    tracker = ExitTracker(peak_price_usd=1.0)
    reason = engine.evaluate(
        position=pos,
        current_price_usd=0.89,
        momentum=None,
        hold_seconds=2.0,
        tracker=tracker,
    )
    assert reason is not None
    assert "hard stop" in reason


def test_trailing_exit_after_profit_peak():
    engine = ExitEngine()
    pos = position()
    tracker = ExitTracker(peak_price_usd=1.20)
    reason = engine.evaluate(
        position=pos,
        current_price_usd=1.10,
        momentum=None,
        hold_seconds=5.0,
        tracker=tracker,
    )
    assert reason is not None
    assert "trailing momentum" in reason
