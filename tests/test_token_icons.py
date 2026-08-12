import struct

from pumpburst.main import _add_icon_urls
from pumpburst.token_icons import normalize_content_url, parse_metaplex_uri


def _borsh_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw


def test_parse_metaplex_uri_from_stable_prefix():
    raw = (
        b"\x04"
        + bytes(32)
        + bytes(32)
        + _borsh_string("Meme Token")
        + _borsh_string("MEME")
        + _borsh_string("ipfs://QmMetadata/metadata.json")
    )
    assert parse_metaplex_uri(raw) == "ipfs://QmMetadata/metadata.json"


def test_normalize_content_url_supports_ipfs_arweave_and_https():
    assert normalize_content_url("ipfs://QmImage") == "https://ipfs.io/ipfs/QmImage"
    assert normalize_content_url("ar://abc123") == "https://arweave.net/abc123"
    assert normalize_content_url("https://example.com/token.png") == "https://example.com/token.png"
    assert normalize_content_url("javascript:alert(1)") is None


def test_dashboard_rows_receive_same_origin_icon_endpoint():
    payload = {
        "new": [{"mint": "Mint111", "symbol": "A"}],
        "selected": [],
        "rejected": [{"mint": "Mint222", "symbol": "B"}],
        "open_positions": [{"mint": "Mint333", "symbol": "C"}],
        "closed_trades": [{"mint": "Mint444", "symbol": "D"}],
    }
    _add_icon_urls(payload)
    assert payload["new"][0]["icon_url"] == "/api/token-icon/Mint111"
    assert payload["rejected"][0]["icon_url"] == "/api/token-icon/Mint222"
    assert payload["open_positions"][0]["icon_url"] == "/api/token-icon/Mint333"
    assert payload["closed_trades"][0]["icon_url"] == "/api/token-icon/Mint444"
