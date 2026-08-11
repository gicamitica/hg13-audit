import asyncio

from pumpburst.config import settings
from pumpburst.jupiter import JupiterClient


def test_jupiter_is_configured_without_api_key(monkeypatch):
    monkeypatch.setattr(settings, "jupiter_api_key", None)
    monkeypatch.setattr(settings, "jupiter_api_url", "https://api.jup.ag")
    assert JupiterClient().configured


def test_jupiter_keyless_quote_omits_api_key_header(monkeypatch):
    monkeypatch.setattr(settings, "jupiter_api_key", None)
    monkeypatch.setattr(settings, "jupiter_api_url", "https://api.jup.ag")

    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "inAmount": "50000000",
                "outAmount": "1234567",
                "otherAmountThreshold": "1000000",
                "priceImpactPct": "0.01",
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, *, params, headers):
            captured["url"] = url
            captured["headers"] = headers
            captured["params"] = params
            return FakeResponse()

    client = JupiterClient()

    async def no_throttle():
        return None

    monkeypatch.setattr(client, "_keyless_throttle", no_throttle)
    monkeypatch.setattr("pumpburst.jupiter.httpx.AsyncClient", FakeAsyncClient)

    quote = asyncio.run(
        client.quote_exact_in(
            input_mint="So11111111111111111111111111111111111111112",
            output_mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
            amount_raw=50_000_000,
        )
    )

    assert captured["url"] == "https://api.jup.ag/swap/v1/quote"
    assert captured["headers"] == {}
    assert quote.out_amount == 1_234_567
