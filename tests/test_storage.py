from datetime import datetime, timezone

from pumpburst.models import ClosedTrade, Position
from pumpburst.storage import SQLiteStore


def make_position() -> Position:
    now = datetime.now(timezone.utc)
    return Position(
        position_id="p1",
        mint="mint",
        symbol="TEST",
        opened_utc=now,
        opened_local=now,
        entry_reference_price=1.0,
        entry_fill_price=1.01,
        quantity=49.0,
        wallet_budget_usd=50.0,
        traded_notional_usd=49.37,
        protocol_fee_usd=0.617,
        network_fee_usd=0.005,
        priority_fee_usd=0.01,
        entry_slippage_bps=100.0,
        latency_ms=500,
        metadata={"entry_price_sol": 0.001},
    )


def make_trade(position: Position, pnl: float = 5.0) -> ClosedTrade:
    now = datetime.now(timezone.utc)
    return ClosedTrade(
        position_id=position.position_id,
        mint=position.mint,
        symbol=position.symbol,
        opened_utc=position.opened_utc,
        closed_utc=now,
        opened_local=position.opened_local,
        closed_local=now,
        quantity=position.quantity,
        entry_fill_price=position.entry_fill_price,
        exit_reference_price=1.15,
        exit_fill_price=1.14,
        gross_exit_usd=56.0,
        exit_protocol_fee_usd=0.7,
        exit_network_fee_usd=0.005,
        exit_priority_fee_usd=0.01,
        net_exit_usd=50.0 + pnl,
        total_entry_cost_usd=50.0,
        pnl_usd=pnl,
        return_pct=pnl / 50.0 * 100,
        exit_slippage_bps=80.0,
        exit_reason="test",
        hold_ms=1234,
    )


def test_position_and_trade_survive_reopen(tmp_path):
    path = tmp_path / "pumpburst.sqlite3"
    store = SQLiteStore(str(path))
    pos = make_position()
    store.save_position(pos)
    store.close()

    reopened = SQLiteStore(str(path))
    loaded = reopened.load_positions()
    assert len(loaded) == 1
    assert loaded[0].position_id == pos.position_id

    trade = make_trade(loaded[0], pnl=5.0)
    reopened.close_position(trade)
    assert reopened.load_positions() == []
    realized, count, wins = reopened.ledger_summary()
    assert realized == 5.0
    assert count == 1
    assert wins == 1
    reopened.close()
