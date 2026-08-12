from pumpburst.control import TradingControl, trading_control
from pumpburst.runtime import PendingEntry, PumpBurstRuntime, TokenContext
from pumpburst.state import RuntimeState
from pumpburst.timeutil import monotonic_ms, now_utc


def test_control_defaults_paused_and_toggles():
    control = TradingControl()
    assert control.enabled is False
    assert control.as_json()["status"] == "PAUSED"
    assert control.generation == 0

    control.start()
    first_generation = control.generation
    assert control.enabled is True
    assert control.started_utc is not None
    assert control.as_json()["status"] == "RUNNING"

    control.stop()
    assert control.enabled is False
    assert control.generation == first_generation + 1
    assert control.as_json()["status"] == "PAUSED"

    control.start()
    assert control.generation == first_generation + 2


def test_runtime_pause_cancels_pending_entry():
    state = RuntimeState()
    runtime = PumpBurstRuntime(state)
    now = monotonic_ms()
    ctx = TokenContext(
        mint="mint",
        symbol="TEST",
        name="Test",
        launch_utc=now_utc(),
        launch_mono_ms=now,
        pending_entry=PendingEntry(
            signal_mono_ms=now,
            target_mono_ms=now + 500,
            signal_price_sol=1.0,
            signal_reason="test",
        ),
    )
    runtime.contexts[ctx.mint] = ctx
    trading_control.start()
    runtime.pause_entries()
    assert trading_control.enabled is False
    assert ctx.pending_entry is None
