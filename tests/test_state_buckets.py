from datetime import datetime, timezone

from pumpburst.models import Decision, LaunchView
from pumpburst.state import RuntimeState


def _launch(decision: Decision) -> LaunchView:
    now = datetime.now(timezone.utc)
    return LaunchView(
        mint="mint-demo",
        symbol="DEMO",
        name="Demo",
        launch_utc=now,
        launch_local=now,
        decision=decision,
        reason=decision.value,
    )


def test_selected_bucket_does_not_keep_stale_decision():
    state = RuntimeState()
    launch = _launch(Decision.SELECT)
    state.upsert_launch(launch)
    assert [item.mint for item in state.selected] == ["mint-demo"]

    launch.decision = Decision.WATCH
    launch.reason = "weakened"
    state.upsert_launch(launch)
    assert list(state.selected) == []

    launch.decision = Decision.REJECT
    launch.reason = "failed"
    state.upsert_launch(launch)
    assert list(state.selected) == []
    assert [item.mint for item in state.rejected] == ["mint-demo"]


def test_reset_trading_session_clears_feed_buckets_not_ledger():
    state = RuntimeState()
    launch = _launch(Decision.REJECT)
    state.upsert_launch(launch)
    state.note_feed_event()
    state.note_feed_event()

    assert state.feed_events == 2
    assert state.feed_events_total == 2
    assert state.rejected

    state.reset_trading_session()

    assert state.feed_events == 0
    assert state.feed_events_total == 2
    assert state.feed_session_started_utc is not None
    assert state.launches == {}
    assert list(state.selected) == []
    assert list(state.rejected) == []


def test_dashboard_exposes_session_and_total_feed_counts():
    state = RuntimeState()
    state.note_feed_event()
    state.reset_trading_session()
    state.note_feed_event()
    payload = state.dashboard()

    assert payload["feed"]["events"] == 1
    assert payload["feed"]["events_since_start"] == 1
    assert payload["feed"]["events_total"] == 2
