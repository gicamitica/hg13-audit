import pytest

from pumpburst.config import settings
from pumpburst.execution.migration_paper import MigrationPaperExecutor


def test_slippage_is_tolerance_not_forced_fill(monkeypatch):
    monkeypatch.setattr(settings, "slippage_pct", 15.0)
    monkeypatch.setattr(settings, "pumpportal_service_fee_pct", 1.0)
    executor = MigrationPaperExecutor()
    pos = executor.open_quoted(
        mint="mint",
        symbol="TEST",
        source="PUMPFUN",
        token_quantity=1000.0,
        trade_sol=0.05,
        sol_usd=150.0,
        actual_price_impact_bps=25.0,
    )
    # Quote price is $7.50 / 1000 tokens. The 15% tolerance must not
    # artificially move the PAPER fill to 15% worse.
    assert pos.entry_fill_price == pytest.approx(0.0075)
    assert pos.entry_slippage_bps == pytest.approx(25.0)
    assert pos.metadata["allowed_slippage_pct"] == pytest.approx(15.0)
    assert pos.metadata["intended_live_route"] == "PUMPPORTAL"


def test_manual_sell_closes_full_quote():
    executor = MigrationPaperExecutor()
    pos = executor.open_quoted(
        mint="mint",
        symbol="TEST",
        source="METEORA",
        token_quantity=1000.0,
        trade_sol=0.05,
        sol_usd=150.0,
        actual_price_impact_bps=10.0,
    )
    trade = executor.close_quoted(
        position=pos,
        quoted_sol_out=0.06,
        sol_usd=150.0,
        actual_price_impact_bps=20.0,
    )
    assert trade.quantity == pos.quantity
    assert trade.exit_reason == "manual sell 100% (transcript)"
    assert trade.pnl_usd > 0
