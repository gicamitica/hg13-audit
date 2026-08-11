import struct

import base58

from pumpburst.pumpfun import (
    CREATE_EVENT_DISC,
    TRADE_EVENT_DISC,
    PumpCreateEvent,
    PumpTradeEvent,
    decode_event_bytes,
)


def s(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("<I", len(raw)) + raw


def pk(byte: int) -> bytes:
    return bytes([byte]) * 32


def test_decode_create_event():
    payload = b"".join(
        [
            s("Test Meme"),
            s("TEST"),
            s("https://example.invalid/meta.json"),
            pk(1),
            pk(2),
            pk(3),
            pk(4),
            struct.pack("<q", 1_700_000_000),
            struct.pack("<Q", 1_073_000_000_000_000),
            struct.pack("<Q", 30_000_000_000),
            struct.pack("<Q", 793_100_000_000_000),
            struct.pack("<Q", 1_000_000_000_000_000),
            pk(5),
            b"\x00",
            b"\x00",
            bytes(32),
            struct.pack("<Q", 30_000_000_000),
        ]
    )
    event = decode_event_bytes(CREATE_EVENT_DISC + payload)
    assert isinstance(event, PumpCreateEvent)
    assert event.name == "Test Meme"
    assert event.symbol == "TEST"
    assert event.mint == base58.b58encode(pk(1)).decode()
    assert event.virtual_sol_reserves == 30_000_000_000
    assert event.is_sol_paired is True


def test_decode_trade_event_with_anchor_prefix():
    payload = b"".join(
        [
            pk(1),
            struct.pack("<Q", 500_000_000),
            struct.pack("<Q", 12_000_000_000),
            b"\x01",
            pk(3),
            struct.pack("<q", 1_700_000_001),
            struct.pack("<Q", 31_000_000_000),
            struct.pack("<Q", 1_050_000_000_000_000),
            struct.pack("<Q", 1_000_000_000),
            struct.pack("<Q", 770_000_000_000_000),
            pk(6),
            struct.pack("<Q", 95),
            struct.pack("<Q", 4_750_000),
            pk(4),
            struct.pack("<Q", 30),
        ]
    )
    event = decode_event_bytes(b"ANCHOR12" + TRADE_EVENT_DISC + payload)
    assert isinstance(event, PumpTradeEvent)
    assert event.is_buy is True
    assert event.sol_amount_ui == 0.5
    assert event.fee_basis_points == 95
    assert event.creator_fee_basis_points == 30
    assert event.price_sol > 0
