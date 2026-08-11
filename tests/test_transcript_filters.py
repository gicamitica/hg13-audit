from datetime import timedelta

from pumpburst.config import settings
from pumpburst.timeutil import now_utc
from pumpburst.transcript_filters import TranscriptFilters


def test_clean_fresh_migration_passes(monkeypatch):
    monkeypatch.setattr(settings, "migration_fresh_seconds", 60.0)
    f = TranscriptFilters()
    result = f.evaluate(
        name="Clean Meme",
        migration_utc=now_utc(),
        creator="dev-wallet",
        dev_token_count=2,
    )
    assert result.passed


def test_duplicate_name_is_killed_in_session():
    f = TranscriptFilters()
    first = f.evaluate(
        name="Same Coin",
        migration_utc=now_utc(),
        creator="dev-a",
        dev_token_count=1,
    )
    second = f.evaluate(
        name="  same   coin ",
        migration_utc=now_utc(),
        creator="dev-b",
        dev_token_count=1,
    )
    assert first.passed
    assert not second.passed
    assert "duplicate" in second.reason


def test_serial_dev_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "max_dev_tokens", 5)
    f = TranscriptFilters()
    result = f.evaluate(
        name="Good Name",
        migration_utc=now_utc(),
        creator="serial-dev",
        dev_token_count=6,
    )
    assert not result.passed
    assert "dev a lansat" in result.reason


def test_stale_and_blacklisted_are_rejected(monkeypatch):
    monkeypatch.setattr(settings, "migration_fresh_seconds", 30.0)
    f = TranscriptFilters()
    stale = f.evaluate(
        name="Fresh Looking",
        migration_utc=now_utc() - timedelta(seconds=31),
        creator="dev",
        dev_token_count=1,
    )
    assert not stale.passed
    assert "stale" in stale.reason

    f2 = TranscriptFilters()
    bad = f2.evaluate(
        name="Ultra Tesla Coin",
        migration_utc=now_utc(),
        creator="dev",
        dev_token_count=1,
    )
    assert not bad.passed
    assert "blacklist keyword" in bad.reason
