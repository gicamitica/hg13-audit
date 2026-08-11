import pytest

from pumpburst.execution.paper import PaperExecutor


def test_round_trip_includes_fees_and_slippage():
    executor = PaperExecutor()
    position = executor.open_position(
        mint="demo",
        symbol="DEMO",
        reference_price=1.0,
        wallet_budget_usd=50.0,
        slippage_bps=100,
        latency_ms=500,
        metadata={"signal_reason": "burst", "signal_price_sol": 0.001},
    )

    trade = executor.close_position(
        position=position,
        reference_price=1.20,
        exit_reason="MOMENTUM_BREAK",
        slippage_bps=100,
        latency_ms=500,
        metadata={"signal_return_pct": 18.0, "execution_return_pct_before_sell_impact": 19.0},
    )

    assert position.entry_fill_price == pytest.approx(1.01)
    assert trade.exit_fill_price == pytest.approx(1.188)
    assert trade.pnl_usd == pytest.approx(7.3275, rel=1e-4)
    assert trade.return_pct == pytest.approx(14.6551, rel=1e-4)
    assert trade.return_pct < 20.0
    assert trade.audit["entry"]["signal_reason"] == "burst"
    assert trade.audit["entry"]["curve_impact_bps"] == pytest.approx(100)
    assert trade.audit["exit"]["signal_return_pct"] == pytest.approx(18.0)
    assert trade.audit["exit"]["execution_return_pct_before_sell_impact"] == pytest.approx(19.0)
    assert trade.audit["exit"]["latency_ms"] == 500


def test_buy_budget_is_total_wallet_debit():
    executor = PaperExecutor()
    position = executor.open_position(
        mint="demo",
        symbol="DEMO",
        reference_price=1.0,
        wallet_budget_usd=50.0,
        slippage_bps=0,
        latency_ms=0,
    )
    accounted = (
        position.traded_notional_usd
        + position.protocol_fee_usd
        + position.network_fee_usd
        + position.priority_fee_usd
    )
    assert accounted == pytest.approx(50.0)
