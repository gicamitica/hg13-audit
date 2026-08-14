import asyncio

from pumpburst import first_price_scalp_runtime as module
from pumpburst.first_price_scalp_runtime import FirstPricePumpLogsListener
from pumpburst.pumpfun import DEFAULT_PUBKEY, PumpCreateEvent, PumpTradeEvent


def create_event() -> PumpCreateEvent:
    return PumpCreateEvent(
        name="Batch",
        symbol="BATCH",
        uri="",
        mint="MintBatch111111111111111111111111111111111",
        bonding_curve="Curve1111111111111111111111111111111111",
        user="User11111111111111111111111111111111111",
        creator="Creator1111111111111111111111111111111",
        timestamp=1,
        virtual_token_reserves=1_000_000_000_000,
        virtual_sol_reserves=30_000_000_000,
        real_token_reserves=800_000_000_000,
        token_total_supply=1_000_000_000_000,
        quote_mint=DEFAULT_PUBKEY,
    )


def trade_event(mint: str) -> PumpTradeEvent:
    return PumpTradeEvent(
        mint=mint,
        sol_amount=1_000_000_000,
        token_amount=20_000_000_000,
        is_buy=True,
        user="Buyer1111111111111111111111111111111111",
        timestamp=1,
        virtual_sol_reserves=31_000_000_000,
        virtual_token_reserves=980_000_000_000,
        real_sol_reserves=1_000_000_000,
        real_token_reserves=780_000_000_000,
        fee_basis_points=100,
        creator_fee_basis_points=0,
    )


def test_launch_transaction_callback_runs_after_all_same_transaction_trades(monkeypatch) -> None:
    create = create_event()
    trade = trade_event(create.mint)
    order: list[tuple] = []

    async def on_event(event) -> None:
        order.append(("event", type(event).__name__, event.virtual_sol_reserves))

    async def on_complete(signature: str, mints: tuple[str, ...]) -> None:
        order.append(("complete", signature, mints))

    listener = FirstPricePumpLogsListener(
        on_event,
        lambda status, error: None,
        on_launch_transaction_complete=on_complete,
    )
    monkeypatch.setattr(
        module,
        "decode_program_data_logs",
        lambda logs: [create, trade],
    )

    asyncio.run(
        listener._dispatch_notification(
            1,
            {
                "err": None,
                "signature": "launch-signature",
                "logs": ["Program data: test"],
            },
        )
    )

    assert order == [
        ("event", "PumpCreateEvent", 30_000_000_000),
        ("event", "PumpTradeEvent", 31_000_000_000),
        ("complete", "launch-signature", (create.mint,)),
    ]
