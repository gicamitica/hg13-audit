import pytest
from solders.keypair import Keypair
from solders.pubkey import Pubkey

from pumpburst.config import settings
from pumpburst.holder_guard import HolderConcentrationGuard


class FakeRpc:
    def __init__(self, rows, owners, total_supply=1_000_000):
        self.rows = rows
        self.owners = owners
        self.total_supply = total_supply

    async def rpc(self, method, params):
        if method == "getTokenSupply":
            return {"value": {"amount": str(self.total_supply), "decimals": 6}}
        if method == "getTokenLargestAccounts":
            return {"value": self.rows}
        if method == "getMultipleAccounts":
            addresses = params[0]
            return {
                "value": [
                    {
                        "data": {
                            "parsed": {
                                "info": {"owner": self.owners[address]}
                            }
                        }
                    }
                    for address in addresses
                ]
            }
        raise AssertionError(method)


def token_row(address: str, amount: int):
    return {"address": address, "amount": str(amount), "decimals": 6}


def structural_owner() -> str:
    program = Keypair().pubkey()
    pda, _ = Pubkey.find_program_address([b"vault"], program)
    assert not pda.is_on_curve()
    return str(pda)


@pytest.mark.asyncio
async def test_holder_guard_excludes_structural_vault_and_passes_distributed_wallets(monkeypatch):
    monkeypatch.setattr(settings, "holder_guard_max_single_wallet_pct", 8.0)
    monkeypatch.setattr(settings, "holder_guard_max_top5_wallets_pct", 20.0)
    monkeypatch.setattr(settings, "holder_guard_max_top10_wallets_pct", 30.0)

    rows = [token_row("vault", 600_000)]
    owners = {"vault": structural_owner()}
    for idx in range(10):
        account = f"holder-{idx}"
        rows.append(token_row(account, 10_000))
        owners[account] = str(Keypair().pubkey())

    result = await HolderConcentrationGuard(FakeRpc(rows, owners)).check("mint")

    assert result.structural_supply_pct == pytest.approx(60.0)
    assert result.single_wallet_pct == pytest.approx(2.5)
    assert result.top5_wallets_pct == pytest.approx(12.5)
    assert result.top10_wallets_pct == pytest.approx(25.0)


@pytest.mark.asyncio
async def test_holder_guard_rejects_single_wallet_above_limit(monkeypatch):
    monkeypatch.setattr(settings, "holder_guard_max_single_wallet_pct", 8.0)
    monkeypatch.setattr(settings, "holder_guard_max_top5_wallets_pct", 20.0)
    monkeypatch.setattr(settings, "holder_guard_max_top10_wallets_pct", 30.0)

    rows = [token_row("vault", 600_000), token_row("whale", 40_000)]
    owners = {
        "vault": structural_owner(),
        "whale": str(Keypair().pubkey()),
    }

    with pytest.raises(RuntimeError, match="single wallet 10.00% > 8.00%"):
        await HolderConcentrationGuard(FakeRpc(rows, owners)).check("mint")


@pytest.mark.asyncio
async def test_holder_guard_fails_closed_when_owner_resolution_is_incomplete():
    rows = [token_row("holder", 10_000)]

    class BrokenRpc(FakeRpc):
        async def rpc(self, method, params):
            if method == "getMultipleAccounts":
                return {"value": []}
            return await super().rpc(method, params)

    with pytest.raises(RuntimeError, match="owner resolution incompletă"):
        await HolderConcentrationGuard(
            BrokenRpc(rows, {"holder": str(Keypair().pubkey())})
        ).check("mint")
