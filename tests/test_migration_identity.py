import asyncio

from pumpburst.migration_feeds import MigrationEvent
from pumpburst.migration_runtime import TranscriptMigrationRuntime
from pumpburst.timeutil import now_utc


class IdentityRpcStub:
    def __init__(self):
        self.decimals_calls = 0

    async def _metaplex_name_symbol(self, _mint):
        raise AssertionError("metadata fallback should not be needed")

    async def _token2022_name_symbol(self, _mint):
        raise AssertionError("metadata fallback should not be needed")

    async def creator_for_mint(self, _mint):
        raise AssertionError("creator fallback should not be needed")

    async def token_decimals(self, _mint):
        self.decimals_calls += 1
        raise RuntimeError("mint not visible yet")


def test_filter_identity_does_not_require_token_supply():
    rpc = IdentityRpcStub()
    runtime = TranscriptMigrationRuntime.__new__(TranscriptMigrationRuntime)
    runtime.rpc = rpc

    event = MigrationEvent(
        source="PUMPFUN",
        mint="Mint111111111111111111111111111111111111111",
        signature="sig",
        occurred_utc=now_utc(),
        creator="Creator1111111111111111111111111111111111111",
        name="ANSEM",
        symbol="ANSEM",
    )

    identity = asyncio.run(runtime._identity(event))

    assert identity.name == "ANSEM"
    assert identity.symbol == "ANSEM"
    assert identity.creator == event.creator
    assert identity.decimals == -1
    assert rpc.decimals_calls == 0


class DelayedDecimalsRpcStub:
    def __init__(self):
        self.calls = 0

    async def token_decimals(self, _mint):
        self.calls += 1
        if self.calls < 3:
            raise RuntimeError("account not propagated")
        return 6


def test_buy_decimals_retries_short_rpc_propagation_lag():
    rpc = DelayedDecimalsRpcStub()
    runtime = TranscriptMigrationRuntime.__new__(TranscriptMigrationRuntime)
    runtime.rpc = rpc

    decimals = asyncio.run(runtime._buy_decimals("mint"))

    assert decimals == 6
    assert rpc.calls == 3
