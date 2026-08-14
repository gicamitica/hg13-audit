from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import BurstEngine, MarketSample


def test_accelerating_launch_requires_two_confirmations_inside_sniper_window():
    engine = BurstEngine(confirmations_required=2, min_buy_sell_ratio=2.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(700, 1.02, 4, 0.20, 0.05),
        MarketSample(1400, 1.06, 10, 0.50, 0.10),
        MarketSample(2200, 1.12, 20, 1.00, 0.15),
        MarketSample(3000, 1.16, 25, 1.30, 0.18),
    ]

    results = [engine.add(sample) for sample in samples]

    assert results[-2].decision is Decision.WATCH
    assert "confirm burst 1/2" in results[-2].reason
    assert results[-1].decision is Decision.SELECT
    assert results[-1].state is MomentumState.CONTINUE
    assert "burst confirmed 2/2" in results[-1].reason
    assert results[-1].price_change_pct > 10
    assert results[-1].price_acceleration_pct_s2 > 0


def test_weak_buy_sell_ratio_breaks_confirmation_streak_inside_window():
    engine = BurstEngine(confirmations_required=2, min_buy_sell_ratio=2.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(700, 1.02, 4, 0.20, 0.02),
        MarketSample(1400, 1.06, 10, 0.50, 0.05),
        MarketSample(2200, 1.12, 20, 1.00, 0.10),
        # Sell flow jumps enough to break buyer dominance.
        MarketSample(3000, 1.15, 26, 1.15, 0.62),
    ]

    results = [engine.add(sample) for sample in samples]

    assert results[-2].decision is Decision.WATCH
    assert "confirm burst 1/2" in results[-2].reason
    assert results[-1].decision is Decision.WATCH
    assert "buy/sell" in results[-1].reason


def test_sniper_window_expires_after_four_seconds():
    engine = BurstEngine(confirmations_required=1, min_buy_sell_ratio=1.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(1000, 1.01, 1, 0.01, 0.00),
        MarketSample(2000, 1.02, 2, 0.02, 0.00),
        MarketSample(4100, 1.30, 20, 2.00, 0.01),
    ]

    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.REJECT
    assert "sniper window expired" in result.reason


def test_late_strong_burst_cannot_be_selected():
    engine = BurstEngine(confirmations_required=1, min_buy_sell_ratio=1.0)
    samples = [
        MarketSample(0, 1.00, 0, 0.00, 0.00),
        MarketSample(1000, 1.00, 1, 0.01, 0.00),
        MarketSample(2000, 1.00, 2, 0.02, 0.00),
        MarketSample(5000, 1.50, 30, 3.00, 0.01),
    ]

    result = None
    for sample in samples:
        result = engine.add(sample)

    assert result is not None
    assert result.decision is Decision.REJECT
    assert result.price_change_pct > 40
    assert "sniper window expired" in result.reason
