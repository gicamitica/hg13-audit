import asyncio

import pytest

from pumpburst.jupiter import JupiterQuote
from pumpburst.migration_runtime import TranscriptMigrationRuntime
from pumpburst.solana_rpc import TokenIdentity


class RpcStub:
    def __init__(self, *, mint_authority=None, freeze_authority=None):
        self.mint_authority = mint_authority
        self.freeze_authority = freeze_authority

    async def rpc(self, method, _params):
        assert method == "getAccountInfo"
        return {
            "value": {
                "data": {
                    "parsed": {
                        "info": {
                            "mintAuthority": self.mint_authority,
                            "freezeAuthority": self.freeze_authority,
                        }
                    }
                }
            }
        }

    async def token_decimals(self, _mint):
        return 6


class JupiterStub:
    def __init__(self, *, sell_lamports=45_000_000, impact=0.001):
        self.sell_lamports = sell_lamports
        self.impact = impact
        self.calls = 0

    async def quote_exact_in(self, *, input_mint, output_mint, amount_raw, **_kwargs):
        self.calls += 1
        if self.calls == 1:
            return JupiterQuote(
                input_mint=input_mint,
                output_mint=output_mint,
                in_amount=amount_raw,
                out_amount=1_000_000,
                other_amount_threshold=900_000,
                price_impact_pct=self.impact,
                raw={},
            )
        return JupiterQuote(
            input_mint=input_mint,
            output_mint=output_mint,
            in_amount=amount_raw,
            out_amount=self.sell_lamports,
            other_amount_threshold=self.sell_lamports,
            price_impact_pct=self.impact,
            raw={},
        )


def identity():
    return TokenIdentity(
        mint="Mint111111111111111111111111111111111111111",
        name="SAFE",
        symbol="SAFE",
        decimals=6,
        creator="Creator1111111111111111111111111111111111111",
    )


def runtime(rpc, jupiter):
    item = TranscriptMigrationRuntime.__new__(TranscriptMigrationRuntime)
    item.rpc = rpc
    item.jupiter = jupiter
    return item


def test_prebuy_rejects_active_mint_authority():
    item = runtime(RpcStub(mint_authority="DevAuthority"), JupiterStub())
    with pytest.raises(RuntimeError, match="mint authority activă"):
        asyncio.run(item._prebuy_risk_check(identity().mint, identity()))


def test_prebuy_rejects_bad_roundtrip_sellability():
    item = runtime(RpcStub(), JupiterStub(sell_lamports=10_000_000))
    with pytest.raises(RuntimeError, match="round-trip"):
        asyncio.run(item._prebuy_risk_check(identity().mint, identity()))


def test_prebuy_accepts_revoked_authorities_and_sellable_route():
    item = runtime(RpcStub(), JupiterStub(sell_lamports=45_000_000))
    result = asyncio.run(item._prebuy_risk_check(identity().mint, identity()))
    assert result.roundtrip_pct == pytest.approx(90.0)
    assert result.entry_impact_pct == pytest.approx(0.1)
    assert result.exit_impact_pct == pytest.approx(0.1)
