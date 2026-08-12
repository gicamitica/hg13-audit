import asyncio
from datetime import timedelta

from pumpburst.control import trading_control
from pumpburst.migration_feeds import MigrationEvent
from pumpburst.models import Decision, LaunchView
from pumpburst.safe_migration_runtime import SafeMigrationRuntime
from pumpburst.state import RuntimeState
from pumpburst.timeutil import now_utc


def event_at(occurred_utc, *, mint="Mint111111111111111111111111111111111111111", signature="sig"):
    return MigrationEvent(
        source="PUMPFUN",
        mint=mint,
        signature=signature,
        occurred_utc=occurred_utc,
        creator="Creator1111111111111111111111111111111111111",
        name="TEST",
        symbol="TEST",
    )


def test_event_before_latest_start_is_rejected():
    before = now_utc() - timedelta(seconds=1)
    trading_control.start()
    assert SafeMigrationRuntime._event_is_from_current_start(event_at(before)) is False


def test_event_after_latest_start_is_allowed():
    trading_control.start()
    after = now_utc() + timedelta(milliseconds=1)
    assert SafeMigrationRuntime._event_is_from_current_start(event_at(after)) is True


def test_stop_start_changes_generation_and_invalidates_old_work():
    trading_control.start()
    generation = trading_control.generation
    trading_control.stop()
    trading_control.start()
    assert trading_control.enabled is True
    assert trading_control.generation != generation


def test_resume_entries_resets_duplicate_and_dashboard_session():
    state = RuntimeState()
    runtime = SafeMigrationRuntime(state)
    runtime.filters.mark_name("OLD NAME")
    state.note_feed_event()
    now = now_utc()
    state.upsert_launch(
        LaunchView(
            mint="old-mint",
            symbol="OLD",
            name="Old",
            launch_utc=now,
            launch_local=now,
            decision=Decision.REJECT,
            reason="old",
        )
    )

    runtime.resume_entries()

    assert runtime.filters.is_duplicate("OLD NAME") is False
    assert state.feed_events == 0
    assert state.feed_events_total == 1
    assert state.launches == {}
    assert list(state.selected) == []
    assert list(state.rejected) == []
    assert trading_control.enabled is True


def test_duplicate_feed_retry_does_not_increment_session_counter():
    state = RuntimeState()
    runtime = SafeMigrationRuntime(state)
    duplicate = event_at(now_utc())
    runtime._seen_signatures.add(duplicate.signature)

    asyncio.run(runtime.on_migration(duplicate))

    assert state.feed_events == 0
    assert state.feed_events_total == 0


def test_late_pre_start_delivery_is_total_only_and_not_in_session():
    state = RuntimeState()
    runtime = SafeMigrationRuntime(state)
    before = now_utc() - timedelta(seconds=1)
    trading_control.start()
    late = event_at(before, mint="late-mint", signature="late-sig")

    asyncio.run(runtime.on_migration(late))

    assert state.feed_events == 0
    assert state.feed_events_total == 1
    assert state.launches == {}
    assert list(state.selected) == []
    assert list(state.rejected) == []
    assert late.signature in runtime._seen_signatures
    assert late.mint in runtime._seen_mints


def test_paused_delivery_is_total_only_and_cannot_be_retroactive():
    state = RuntimeState()
    runtime = SafeMigrationRuntime(state)
    trading_control.stop()
    paused = event_at(now_utc(), mint="paused-mint", signature="paused-sig")

    asyncio.run(runtime.on_migration(paused))

    assert state.feed_events == 0
    assert state.feed_events_total == 1
    assert state.launches == {}
    assert paused.signature in runtime._seen_signatures
    assert paused.mint in runtime._seen_mints
