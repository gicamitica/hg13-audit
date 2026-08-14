import asyncio
from types import SimpleNamespace

from pumpburst.models import Decision, MomentumState
from pumpburst.momentum import MarketSample, MomentumResult
from pumpburst.pumpfun import PumpTradeEvent
from pumpburst.runtime import PendingEntry, TokenContext
from pumpburst.sniper_runtime import SniperBurstRuntime, SniperPumpLogsListener
from pumpburst.timeutil import now_utc


def momentum(decision=Decision.SELECT, state=MomentumState.CONTINUE, price_change_pct=5.0):
    return MomentumResult(
        decision=decision,
        state=state,
        reason="burst",
        price_change_pct=price_change_pct,
        trades_per_sec=4.0,
        buy_sol_per_sec=0.5,
        sell_sol_per_sec=0.1,
        net_flow_sol_per_sec=0.4,
        price_velocity_pct_s=3.0,
        price_acceleration_pct_s2=1.0,
    )


def context(target=1100):
    return TokenContext(
        mint="mint",
        symbol="TEST",
        name="Test",
        launch_utc=now_utc(),
        launch_mono_ms=0,
        pending_entry=PendingEntry(
            signal_mono_ms=1000,
            target_mono_ms=target,
            signal_price_sol=1.0,
            signal_reason="burst",
        ),
        latest_momentum=momentum(),
    )


def trade_event(mint="mint"):
    return PumpTradeEvent(
        mint=mint,
        sol_amount=100_000_000,
        token_amount=1_000_000,
        is_buy=True,
        user="user",
        timestamp=0,
        virtual_sol_reserves=31_000_000_000,
        virtual_token_reserves=900_000_000_000_000,
        real_sol_reserves=1,
        real_token_reserves=1,
        fee_basis_points=125,
        creator_fee_basis_points=0,
    )


def test_sniper_entry_becomes_ready_without_an_extra_market_tick():
    ctx = context()
    assert SniperBurstRuntime._entry_ready(ctx, 1099) is False
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is True


def test_sniper_entry_rejects_reversal_at_latency_boundary():
    ctx = context()
    ctx.latest_momentum = momentum(state=MomentumState.REVERSAL)
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is False


def test_sniper_entry_is_not_ready_after_position_is_traded():
    ctx = context()
    ctx.traded = True
    assert SniperBurstRuntime._entry_ready(ctx, 1100) is False


def test_sniper_entry_cannot_execute_at_deadline():
    ctx = context(target=1400)
    ctx.engine.max_age_ms = 1500
    assert SniperBurstRuntime._entry_ready(ctx, 1499) is True
    assert SniperBurstRuntime._entry_ready(ctx, 1500) is False


def test_sniper_deadline_comes_from_burst_engine():
    ctx = context()
    ctx.engine.max_age_ms = 2500
    assert SniperBurstRuntime._sniper_window_expired(ctx, 2499) is False
    assert SniperBurstRuntime._sniper_window_expired(ctx, 2500) is True


def test_sniper_watchdog_runs_at_ten_milliseconds():
    assert SniperBurstRuntime.WATCHDOG_INTERVAL_SECONDS == 0.01


def test_sniper_uses_processed_logs():
    assert SniperPumpLogsListener.COMMITMENT == "processed"


def test_sniper_launch_entry_policy_is_subsecond_and_no_chase():
    engine = SniperBurstRuntime._new_entry_engine()
    assert engine.min_age_ms == 100
    assert engine.max_age_ms == 1500
    assert engine.min_samples == 4
    assert engine.min_price_change_pct == 0.75
    assert engine.min_acceleration_pct_s2 == 0.02
    assert engine.min_buy_sell_ratio == 1.5
    assert engine.confirmations_required == 1
    assert SniperBurstRuntime.ENTRY_LATENCY_MS == 25
    assert SniperBurstRuntime.MAX_ENTRY_MOVE_PCT == 8.0


def test_sniper_does_not_select_before_acceleration_is_measurable():
    engine = SniperBurstRuntime._new_entry_engine()
    results = [
        engine.add(MarketSample(0, 1.000, 0, 0.00, 0.00)),
        engine.add(MarketSample(120, 1.010, 1, 0.10, 0.00)),
        engine.add(MarketSample(220, 1.020, 2, 0.20, 0.00)),
    ]
    assert results[-1].decision is Decision.WATCH
    assert results[-1].price_acceleration_pct_s2 == 0.0
    assert "samples=3" in results[-1].reason


def test_sniper_rejects_flat_acceleration_after_four_samples():
    engine = SniperBurstRuntime._new_entry_engine()
    samples = [
        MarketSample(0, 1.000, 0, 0.00, 0.00),
        MarketSample(100, 1.010, 1, 0.10, 0.00),
        MarketSample(200, 1.020, 2, 0.20, 0.00),
        MarketSample(300, 1.030, 3, 0.30, 0.00),
    ]
    result = None
    for sample in samples:
        result = engine.add(sample)
    assert result is not None
    assert result.decision is Decision.WATCH
    assert result.price_acceleration_pct_s2 <= engine.min_acceleration_pct_s2
    assert "accel" in result.reason


def test_sniper_retimes_buy_to_25ms():
    ctx = context(target=1100)
    SniperBurstRuntime._retime_pending_entry(ctx)
    assert ctx.pending_entry.target_mono_ms == 1025


def test_sniper_refuses_to_chase_move_over_eight_percent():
    assert SniperBurstRuntime._entry_move_too_late(momentum(price_change_pct=8.01)) is True
    assert SniperBurstRuntime._entry_move_too_late(momentum(price_change_pct=8.0)) is False


def test_global_processed_trade_is_forwarded_for_just_created_tracked_mint(monkeypatch):
    delivered = []

    async def on_event(event):
        delivered.append(event)

    listener = SniperPumpLogsListener(on_event, lambda *_: None)
    listener._tracked_mints.add("mint")
    listener._subscription_mints[7] = None
    monkeypatch.setattr(
        "pumpburst.sniper_runtime.decode_program_data_logs",
        lambda _logs: [trade_event("mint")],
    )

    asyncio.run(
        listener._dispatch_notification(
            7,
            {"signature": "sig-fast", "logs": ["Program data: x"], "err": None},
        )
    )
    assert len(delivered) == 1
    assert delivered[0].mint == "mint"


def test_global_trade_for_untracked_mint_is_ignored(monkeypatch):
    delivered = []

    async def on_event(event):
        delivered.append(event)

    listener = SniperPumpLogsListener(on_event, lambda *_: None)
    listener._subscription_mints[7] = None
    monkeypatch.setattr(
        "pumpburst.sniper_runtime.decode_program_data_logs",
        lambda _logs: [trade_event("other")],
    )

    asyncio.run(
        listener._dispatch_notification(
            7,
            {"signature": "sig-other", "logs": ["Program data: x"], "err": None},
        )
    )
    assert delivered == []


def test_global_and_mint_specific_duplicate_signature_is_counted_once(monkeypatch):
    delivered = []

    async def on_event(event):
        delivered.append(event)

    listener = SniperPumpLogsListener(on_event, lambda *_: None)
    listener._tracked_mints.add("mint")
    listener._subscription_mints[7] = None
    monkeypatch.setattr(
        "pumpburst.sniper_runtime.decode_program_data_logs",
        lambda _logs: [trade_event("mint")],
    )

    value = {"signature": "same-sig", "logs": ["Program data: x"], "err": None}
    asyncio.run(listener._dispatch_notification(7, value))
    asyncio.run(listener._dispatch_notification(7, value))
    assert len(delivered) == 1


def test_sniper_scalp_policy_is_short_and_profit_first():
    assert SniperBurstRuntime.EXIT_LATENCY_MS == 25
    assert SniperBurstRuntime.TAKE_PROFIT_PCT == 10.0
    assert SniperBurstRuntime.TRAILING_ACTIVATION_PCT == 8.0
    assert SniperBurstRuntime.TRAILING_DRAWDOWN_PCT == 2.5
    assert SniperBurstRuntime.MAX_HOLD_SECONDS == 5.0


def test_take_profit_does_not_fire_below_target():
    assert SniperBurstRuntime._take_profit_reason(100.0, 109.99) is None


def test_take_profit_fires_at_target():
    assert SniperBurstRuntime._take_profit_reason(100.0, 110.0) == "take profit +10.00%"


def test_restart_recovery_restores_persisted_curve_state():
    position = SimpleNamespace(
        metadata={
            "entry_price_sol": 0.00000123,
            "virtual_sol_reserves": 31_000_000_000,
            "virtual_token_reserves": 900_000_000_000_000,
        }
    )
    assert SniperBurstRuntime._restored_curve_state(position) == (
        31_000_000_000,
        900_000_000_000_000,
        0.00000123,
    )


def test_restart_recovery_prefers_newer_persisted_curve_mark():
    position = SimpleNamespace(
        metadata={
            "entry_price_sol": 1.0,
            "virtual_sol_reserves": 10,
            "virtual_token_reserves": 20,
            "last_price_sol": 2.0,
            "last_virtual_sol_reserves": 30,
            "last_virtual_token_reserves": 40,
        }
    )
    assert SniperBurstRuntime._restored_curve_state(position) == (30, 40, 2.0)
