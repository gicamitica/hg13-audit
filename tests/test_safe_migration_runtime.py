from datetime import timedelta

from pumpburst.control import trading_control
from pumpburst.migration_feeds import MigrationEvent
from pumpburst.safe_migration_runtime import SafeMigrationRuntime
from pumpburst.timeutil import now_utc


def event_at(occurred_utc):
    return MigrationEvent(
        source="PUMPFUN",
        mint="Mint111111111111111111111111111111111111111",
        signature="sig",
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
