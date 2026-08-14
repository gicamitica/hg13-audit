import asyncio
from types import SimpleNamespace

from pumpburst import first_price_scalp_runtime as module
from pumpburst.control import trading_control
from pumpburst.first_price_scalp_runtime import FirstPriceScalpRuntime
from pumpburst.runtime import PendingEntry, TokenContext
from pumpburst.state import RuntimeState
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
            target_mono_ms=600,
            signal_price_sol=1.0,
            signal_reason="first price",
        ),
    )


def test_first_price_entry_does_not_require_momentum() -> None:
    ctx = context()
    ctx.latest_momentum = None
    assert FirstPriceScalpRuntime._entry_ready(ctx, 599) is False
    assert FirstPriceScalpRuntime._entry_ready(ctx, 600) is True


def test_first_price_entry_models_execution_latency() -> None:
    assert FirstPriceScalpRuntime.ENTRY_LATENCY_MS == 500


def test_fixed_scalp_exit_does_not_extend_five_second_hold() -> None:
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


def test_queue_waits_for_execution_latency_instead_of_filling_immediately(monkeypatch) -> None:
    runtime = FirstPriceScalpRuntime(RuntimeState())
    ctx = TokenContext(
        mint="mint-latency",
        symbol="LAT",
        name="Latency",
        launch_utc=now_utc(),
        launch_mono_ms=1_000,
        last_trade_mono_ms=1_000,
        last_price_sol=3.0e-8,
        last_virtual_sol_reserves=30_000_000_000,
        last_virtual_token_reserves=1_000_000_000_000_000,
    )
    monkeypatch.setattr(module, "monotonic_ms", lambda: 1_000)
    trading_control.start()
    try:
        asyncio.run(runtime._queue_first_price_entry(ctx, reason="launch final curve"))
    finally:
        trading_control.stop()

    assert ctx.pending_entry is not None
    assert ctx.pending_entry.signal_mono_ms == 1_000
    assert ctx.pending_entry.target_mono_ms == 1_500
    assert ctx.position_id is None


def test_entry_fill_uses_current_curve_not_old_signal_price(monkeypatch) -> None:
    state = RuntimeState()
    runtime = FirstPriceScalpRuntime(state)
    ctx = TokenContext(
        mint="mint-current-curve",
        symbol="CURVE",
        name="Curve",
        launch_utc=now_utc(),
        launch_mono_ms=1_000,
        last_trade_mono_ms=1_490,
        last_price_sol=4.0e-8,
        last_virtual_sol_reserves=40_000_000_000,
        last_virtual_token_reserves=1_000_000_000_000_000,
        pending_entry=PendingEntry(
            signal_mono_ms=1_000,
            target_mono_ms=1_500,
            signal_price_sol=3.0e-8,
            signal_reason="launch final curve",
        ),
    )
    runtime.contexts[ctx.mint] = ctx

    monkeypatch.setattr(module, "monotonic_ms", lambda: 1_500)
    monkeypatch.setattr(
        module.sol_usd_oracle,
        "cached_price",
        lambda **kwargs: 200.0,
    )
    monkeypatch.setattr(
        module.sol_usd_oracle,
        "cache_age_seconds",
        lambda: 0.2,
    )

    trading_control.start()
    try:
        asyncio.run(runtime._execute_entry(ctx, 1_500))
    finally:
        trading_control.stop()

    assert len(state.open_positions) == 1
    position = next(iter(state.open_positions.values()))
    assert position.metadata["signal_price_sol"] == 3.0e-8
    assert position.metadata["entry_price_sol"] == 4.0e-8
    assert position.metadata["paper_fill_basis"] == "CURRENT_CURVE_AFTER_EXECUTION_LATENCY"
    assert position.metadata["entry_price_drift_pct"] > 33.0
    assert position.metadata["entry_curve_state_age_ms"] == 10
