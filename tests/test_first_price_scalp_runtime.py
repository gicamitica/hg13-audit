from types import SimpleNamespace

from pumpburst.first_price_scalp_runtime import FirstPriceScalpRuntime
from pumpburst.runtime import PendingEntry, TokenContext
from pumpburst.timeutil import now_utc


def context() -> TokenContext:
    return TokenContext(
        mint="mint",
        symbol="TEST",
        name="Test",
        launch_utc=now_utc(),
        launch_mono_ms=0,
        pending_entry=PendingEntry(
            signal_mono_ms=100,
            target_mono_ms=100,
            signal_price_sol=1.0,
            signal_reason="first price",
        ),
    )


def test_first_price_entry_does_not_require_momentum() -> None:
    ctx = context()
    ctx.latest_momentum = None
    assert FirstPriceScalpRuntime._entry_ready(ctx, 100) is True


def test_first_price_entry_has_no_artificial_latency() -> None:
    assert FirstPriceScalpRuntime.ENTRY_LATENCY_MS == 0


def test_fixed_scalp_exit_has_no_artificial_latency() -> None:
    assert FirstPriceScalpRuntime.EXIT_LATENCY_MS == 0


def test_fixed_scalp_does_not_exit_before_five_seconds() -> None:
    assert FirstPriceScalpRuntime._fixed_exit_reason(hold_seconds=0.0) is None
    assert FirstPriceScalpRuntime._fixed_exit_reason(hold_seconds=4.999) is None


def test_fixed_scalp_exits_at_five_seconds() -> None:
    assert (
        FirstPriceScalpRuntime._fixed_exit_reason(hold_seconds=5.0)
        == "fixed scalp 5.0s"
    )


def test_fixed_scalp_horizon_is_the_only_runtime_hold_limit() -> None:
    assert FirstPriceScalpRuntime.SCALP_SECONDS == 5.0
    assert FirstPriceScalpRuntime.MAX_HOLD_SECONDS == FirstPriceScalpRuntime.SCALP_SECONDS


def test_hold_clock_prefers_monotonic_open_timestamp() -> None:
    position = SimpleNamespace(
        metadata={"opened_monotonic_ms": 1_000},
        opened_utc=now_utc(),
    )
    assert FirstPriceScalpRuntime._hold_seconds(position, 5_999) == 4.999
    assert FirstPriceScalpRuntime._hold_seconds(position, 6_000) == 5.0


def test_exit_uses_entry_sol_usd_snapshot() -> None:
    position = SimpleNamespace(
        metadata={"entry_sol_usd": 201.25},
        entry_reference_price=0.01,
    )
    assert FirstPriceScalpRuntime._position_sol_usd(position) == 201.25
