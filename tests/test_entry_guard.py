from pumpburst.config import settings
from pumpburst.entry_guard import pending_entry_expired


def test_pending_entry_expires_after_target_grace():
    target = 10_000
    assert not pending_entry_expired(
        now_mono_ms=target + settings.pending_entry_expire_ms - 1,
        target_mono_ms=target,
    )
    assert pending_entry_expired(
        now_mono_ms=target + settings.pending_entry_expire_ms,
        target_mono_ms=target,
    )
