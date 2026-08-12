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


def test_duplicate_name_is_committed_only_after_mark():
    f = TranscriptFilters()
    first = f.evaluate(
        name="Same Coin",
        migration_utc=now_utc(),
        creator="dev-a",
        dev_token_count=1,
    )
    assert first.passed
    assert f.is_duplicate("same coin") is False

    f.mark_name("Same Coin")
    assert f.is_duplicate("  same   coin ") is True


def test_rejected_dev_does_not_poison_name(monkeypatch):
    monkeypatch.setattr(settings, "max_dev_tokens", 5)
    f = TranscriptFilters()
    rejected = f.evaluate(
        name="Reusable Name",
        migration_utc=now_utc(),
        creator="serial-dev",
        dev_token_count=6,
    )
    assert not rejected.passed
    assert f.is_duplicate("Reusable Name") is False

    later = f.evaluate(
        name="Reusable Name",
        migration_utc=now_utc(),
        creator="good-dev",
        dev_token_count=1,
    )
    assert later.passed


def test_reset_session_clears_duplicate_memory():
    f = TranscriptFilters()
    f.mark_name("Session Coin")
    assert f.is_duplicate("session coin") is True
    f.reset_session()
    assert f.is_duplicate("session coin") is False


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
    assert f.is_duplicate("Fresh Looking") is False

    f2 = TranscriptFilters()
    bad = f2.evaluate(
        name="Ultra Tesla Coin",
        migration_utc=now_utc(),
        creator="dev",
        dev_token_count=1,
    )
    assert not bad.passed
    assert "blacklist keyword" in bad.reason
    assert f2.is_duplicate("Ultra Tesla Coin") is False
