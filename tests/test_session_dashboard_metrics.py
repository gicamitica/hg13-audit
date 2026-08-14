from datetime import datetime, timedelta, timezone

from pumpburst.models import ClosedTrade, Decision, LaunchView
from pumpburst.state import RuntimeState

UTC = timezone.utc


def trade(*, position_id: str, opened_utc: datetime, pnl: float) -> ClosedTrade:
    closed_utc = opened_utc + timedelta(seconds=5)
    cost = 5.0
    net_exit = cost + pnl
    return ClosedTrade(
        position_id=position_id,
        mint=f"mint-{position_id}",
        symbol=position_id,
        opened_utc=opened_utc,
        closed_utc=closed_utc,
        opened_local=opened_utc,
        closed_local=closed_utc,
        quantity=1.0,
        entry_fill_price=5.0,
        exit_reference_price=net_exit,
        exit_fill_price=net_exit,
        gross_exit_usd=net_exit,
        exit_protocol_fee_usd=0.0,
        exit_network_fee_usd=0.0,
        exit_priority_fee_usd=0.0,
        net_exit_usd=net_exit,
        total_entry_cost_usd=cost,
        pnl_usd=pnl,
        return_pct=pnl / cost * 100,
        exit_slippage_bps=0.0,
        exit_reason="fixed scalp 5.0s",
        hold_ms=5000,
    )


def launch(mint: str, when: datetime) -> LaunchView:
    return LaunchView(
        mint=mint,
        symbol=mint,
        name=mint,
        launch_utc=when,
        launch_local=when,
        decision=Decision.WATCH,
    )


def test_session_financials_exclude_historical_ledger_trades() -> None:
    state = RuntimeState()
    state.realized_pnl_total = 997.0
    state.closed_count_total = 100
    state.wins_total = 40

    start = datetime(2026, 8, 14, 19, 10, tzinfo=UTC)
    state.reset_trading_session(started_utc=start.isoformat())

    # A pre-START position can close after START but must remain lifetime-only.
    state.close_position(
        trade(
            position_id="OLD",
            opened_utc=start - timedelta(seconds=10),
            pnl=3.0,
        )
    )
    state.close_position(
        trade(
            position_id="NEW-WIN",
            opened_utc=start + timedelta(seconds=1),
            pnl=2.0,
        )
    )
    state.close_position(
        trade(
            position_id="NEW-LOSS",
            opened_utc=start + timedelta(seconds=2),
            pnl=-0.5,
        )
    )

    financial = state.dashboard()["financial"]

    assert financial["lifetime_realized_pnl_usd"] == 1001.5
    assert financial["lifetime_closed_trades_count"] == 103
    assert financial["session_realized_pnl_usd"] == 1.5
    assert financial["session_total_pnl_usd"] == 1.5
    assert financial["session_closed_trades_count"] == 2
    assert financial["session_wins"] == 1
    assert financial["session_losses"] == 1
    assert financial["session_win_rate_pct"] == 50.0


def test_session_launches_are_unique_and_freeze_at_stop() -> None:
    state = RuntimeState()
    start = datetime(2026, 8, 14, 19, 10, tzinfo=UTC)
    state.reset_trading_session(started_utc=start.isoformat())

    state.upsert_launch(launch("mint-a", start))
    state.upsert_launch(launch("mint-a", start))
    state.upsert_launch(launch("mint-b", start + timedelta(seconds=1)))
    state.note_feed_event()
    state.note_feed_event()

    active = state.dashboard()
    assert active["feed"]["session_launches"] == 2
    assert active["feed"]["events_since_start"] == 2

    state.end_trading_session()
    state.upsert_launch(launch("mint-c", start + timedelta(seconds=2)))
    state.note_feed_event()

    stopped = state.dashboard()
    assert stopped["feed"]["session_active"] is False
    assert stopped["feed"]["session_launches"] == 2
    # Feed delivery history remains backward compatible; only actual-launch
    # session analytics freeze at STOP.
    assert stopped["feed"]["events_since_start"] == 3
