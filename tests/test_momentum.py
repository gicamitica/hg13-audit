from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import BurstEngine, MarketSample


def test_accelerating_launch_requires_two_confirmations():
    engine = BurstEngine(confirmations_required=2, min_buy_sell_ratio=2.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(2000, 1.02, 4, 0.20, 0.05),
        MarketSample(4000, 1.06, 10, 0.50, 0.10),
        MarketSample(6000, 1.12, 20, 1.00, 0.15),
        MarketSample(7000, 1.16, 25, 1.30, 0.18),
    ]

    results = [engine.add(sample) for sample in samples]

    assert results[-2].decision is Decision.WATCH
    assert "confirm burst 1/2" in results[-2].reason
    assert results[-1].decision is Decision.SELECT
    assert results[-1].state is MomentumState.CONTINUE
    assert "burst confirmat 2/2" in results[-1].reason
    assert results[-1].price_change_pct > 10
    assert results[-1].price_acceleration_pct_s2 > 0


def test_weak_buy_sell_ratio_breaks_confirmation_streak():
    engine = BurstEngine(confirmations_required=2, min_buy_sell_ratio=2.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(2000, 1.02, 4, 0.20, 0.02),
        MarketSample(4000, 1.06, 10, 0.50, 0.05),
        MarketSample(6000, 1.12, 20, 1.00, 0.10),
        # Sell flow jumps enough to break buyer dominance.
        MarketSample(7000, 1.15, 26, 1.15, 0.62),
    ]

    results = [engine.add(sample) for sample in samples]

    assert results[-2].decision is Decision.WATCH
    assert "confirm burst 1/2" in results[-2].reason
    assert results[-1].decision is Decision.WATCH
    assert "buy/sell" in results[-1].reason


def test_stale_flat_launch_is_rejected_with_reason():
    engine = BurstEngine(confirmations_required=2, min_buy_sell_ratio=2.0)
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
