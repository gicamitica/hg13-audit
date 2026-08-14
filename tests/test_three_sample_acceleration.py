from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import MarketSample
from pumpburst.sniper_runtime import SniperBurstRuntime


def test_sniper_can_measure_positive_acceleration_from_create_plus_two_trades():
    engine = SniperBurstRuntime._new_entry_engine()
    samples = [
        MarketSample(0, 1.000, 0, 0.00, 0.00),
        MarketSample(100, 1.005, 1, 0.10, 0.00),
        MarketSample(200, 1.020, 2, 0.20, 0.00),
    ]

    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.SELECT
    assert result.state is MomentumState.CONTINUE
    assert result.price_acceleration_pct_s2 >= engine.min_acceleration_pct_s2
    assert "accel +" in result.reason


def test_sniper_rejects_early_burst_that_is_already_decelerating():
    engine = SniperBurstRuntime._new_entry_engine()
    samples = [
        MarketSample(0, 1.000, 0, 0.00, 0.00),
        MarketSample(100, 1.015, 1, 0.10, 0.00),
        MarketSample(200, 1.020, 2, 0.20, 0.00),
    ]

    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.WATCH
    assert result.state is MomentumState.EXHAUSTING
    assert result.price_acceleration_pct_s2 < 0
    assert "accel" in result.reason
