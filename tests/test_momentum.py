from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import BurstEngine, MarketSample


def test_accelerating_launch_is_selected():
    engine = BurstEngine()
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(2000, 1.02, 4, 0.20, 0.05),
        MarketSample(4000, 1.06, 10, 0.50, 0.10),
        MarketSample(6000, 1.12, 20, 1.00, 0.15),
    ]
    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.SELECT
    assert result.state is MomentumState.CONTINUE
    assert result.price_change_pct > 10
    assert result.price_acceleration_pct_s2 > 0


def test_stale_flat_launch_is_rejected_with_reason():
    engine = BurstEngine()
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(5000, 1.00, 1, 0.01, 0.01),
        MarketSample(10000, 0.99, 2, 0.02, 0.03),
        MarketSample(16000, 0.98, 3, 0.03, 0.05),
    ]
    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.REJECT
    assert "move" in result.reason
