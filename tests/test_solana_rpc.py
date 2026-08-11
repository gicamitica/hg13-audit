import asyncio
import struct

from pumpburst.config import settings
from pumpburst.solana_rpc import SolanaRpcClient, parse_metaplex_metadata


def _borsh_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw


def test_parse_metaplex_name_and_symbol_prefix():
    payload = (
        bytes([4])
        + bytes(32)  # update authority
        + bytes(32)  # mint
        + _borsh_string("Migration Cat\x00\x00")
        + _borsh_string("MCAT\x00")
        + _borsh_string("https://example.invalid/meta.json")
    )
    name, symbol = parse_metaplex_metadata(payload)
    assert name == "Migration Cat"
    assert symbol == "MCAT"


def test_standard_rpc_creation_detector_covers_pump_and_meteora():
    pump_tx = {
        "meta": {
            "logMessages": [
                f"Program {settings.pump_program_id} invoke [1]",
                "Program log: Instruction: CreateV2",
            ]
        }
    }
    meteora_tx = {
        "meta": {
            "logMessages": [
                f"Program {settings.meteora_dbc_program_id} invoke [1]",
                "Program log: Instruction: InitializeVirtualPoolWithSplToken",
            ]
        }
    }
    swap_tx = {
        "meta": {
            "logMessages": [
                f"Program {settings.meteora_dbc_program_id} invoke [1]",
                "Program log: Instruction: Swap",
            ]
        }
    }
    assert SolanaRpcClient._is_creation(pump_tx)
    assert SolanaRpcClient._is_creation(meteora_tx)
    assert not SolanaRpcClient._is_creation(swap_tx)


def test_meteora_creator_uses_dbc_initialize_account_order():
    mint = "BaseMint1111111111111111111111111111111111"
    creator = "Creator22222222222222222222222222222222222"
    tx = {
        "transaction": {
            "message": {
                "instructions": [
                    {
                        "programId": settings.meteora_dbc_program_id,
                        "accounts": [
                            "Config11111111111111111111111111111111111",
                            "Authority1111111111111111111111111111111",
                            creator,
                            mint,
                        ],
                    }
                ]
            }
        }
    }
    assert SolanaRpcClient._meteora_creator_from_creation(tx, mint) == creator


def test_creator_scan_uses_provider_safe_page_size():
    client = SolanaRpcClient("https://example.invalid")
    limits: list[int] = []

    async def fake_signatures(address: str, *, limit: int, before: str | None = None):
        limits.append(limit)
        return []

    client.signatures_for_address = fake_signatures  # type: ignore[method-assign]
    result = asyncio.run(client.creator_for_mint("Mint111111111111111111111111111111111111"))

    assert result is None
    assert limits == [min(settings.dev_history_page_size, 100)]


def test_migration_config_no_longer_requires_helius():
    assert settings.solana_http_url.startswith("https://")
    assert settings.solana_ws_url.startswith("wss://")
    assert not hasattr(settings, "helius_api_key")
