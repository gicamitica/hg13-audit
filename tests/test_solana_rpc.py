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
                "Program log: Instruction: InitializeVirtualPool",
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


def test_migration_config_no_longer_requires_helius():
    assert settings.solana_http_url.startswith("https://")
    assert settings.solana_ws_url.startswith("wss://")
    assert not hasattr(settings, "helius_api_key")
