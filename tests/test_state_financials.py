from datetime import datetime, timezone

import pytest

from pumpburst.models import Position
from pumpburst.state import RuntimeState


def make_position(*, cost: float, mark: float) -> Position:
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
        wallet_budget_usd=cost,
        traded_notional_usd=cost,
        protocol_fee_usd=0.0,
        network_fee_usd=0.0,
        priority_fee_usd=0.0,
        entry_slippage_bps=0.0,
        latency_ms=0,
        metadata={"mark_net_usd": mark, "paper_pnl_usd": mark - cost},
    )


def test_dashboard_includes_unrealized_pnl_in_total_equity():
    state = RuntimeState()
    state.realized_pnl_total = 8.0
    state.open_positions["p1"] = make_position(cost=20.0, mark=2.0)

    payload = state.dashboard()
    financial = payload["financial"]

    assert financial["open_cost_usd"] == pytest.approx(20.0)
    assert financial["open_value_usd"] == pytest.approx(2.0)
    assert financial["unrealized_pnl_usd"] == pytest.approx(-18.0)
    assert financial["total_pnl_usd"] == pytest.approx(-10.0)
    assert financial["equity_usd"] == pytest.approx(990.0)
    assert payload["paper_pnl_usd"] == pytest.approx(-10.0)
