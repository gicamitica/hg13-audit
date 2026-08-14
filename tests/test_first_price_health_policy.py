from pumpburst import main
from pumpburst.first_price_scalp_runtime import FirstPriceScalpRuntime


def test_first_price_health_policy_reports_only_active_guards(monkeypatch) -> None:
    runtime = FirstPriceScalpRuntime(main.runtime_state)
    monkeypatch.setattr(main, "pump_runtime", runtime)

    assert main._runtime_policy() == {
        "runtime": "FIRST_PRICE_SCALP",
        "entry_policy": "FIRST_VALID_PRICE",
        "entry_basis": "POST_LAUNCH_TRANSACTION_FINAL_CURVE",
        "entry_guard_enabled": False,
        "scalp_seconds": 5.0,
        "entry_market_filters": False,
        "early_exit_filters": False,
        "fixed_scalp_enabled": True,
    }
    assert main._active_guard_flags() == {
        "holder_guard_enabled": False,
        "exit_guard_enabled": False,
    }
