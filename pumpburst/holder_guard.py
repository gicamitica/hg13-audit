from __future__ import annotations

import asyncio
from dataclasses import dataclass

from solders.pubkey import Pubkey

from .config import settings
from .solana_rpc import SolanaRpcClient


@dataclass(slots=True, frozen=True)
class HolderConcentration:
    single_wallet_pct: float
    top5_wallets_pct: float
    top10_wallets_pct: float
    wallets_seen: int
    structural_supply_pct: float


class HolderConcentrationGuard:
    """Fail-closed concentration check using only standard Solana JSON-RPC.

    getTokenLargestAccounts returns token accounts, not wallet owners. We resolve
    those token accounts with getMultipleAccounts, aggregate balances by owner,
    and exclude off-curve owners (program-derived pool/vault authorities) from
    wallet concentration. Holder percentages are measured against total token
    supply so large structural pool/vault balances do not artificially inflate
    wallet concentration after migration.
    """

    def __init__(self, rpc: SolanaRpcClient) -> None:
        self.rpc = rpc

    @staticmethod
    def _raw_amount(row: dict) -> int:
        raw = row.get("amount")
        if raw is None:
            ui = row.get("uiAmountString")
            decimals = row.get("decimals")
            if ui is not None and isinstance(decimals, int):
                return int(round(float(ui) * (10**decimals)))
            raise RuntimeError("HOLDER GUARD: amount lipsă")
        return int(raw)

    @staticmethod
    def _owner_from_account(value: object) -> str:
        if not isinstance(value, dict):
            raise RuntimeError("HOLDER GUARD: token account indisponibil")
        data = value.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else None
        info = parsed.get("info") if isinstance(parsed, dict) else None
        owner = info.get("owner") if isinstance(info, dict) else None
        if not owner:
            raise RuntimeError("HOLDER GUARD: owner token account indisponibil")
        return str(owner)

    async def _largest_accounts(self, mint: str) -> object:
        """Retry only the brief post-migration RPC propagation race.

        A freshly migrated mint can be visible to one RPC method a fraction of a
        second before getTokenLargestAccounts indexes it. Keep the guard
        fail-closed, but allow two bounded retries (0.25s + 0.50s). Other RPC
        errors are never retried here.
        """
        delays = (0.0, 0.25, 0.50)
        last_error: RuntimeError | None = None
        for attempt, delay in enumerate(delays):
            if delay:
                await asyncio.sleep(delay)
            try:
                return await self.rpc.rpc(
                    "getTokenLargestAccounts", [mint, {"commitment": "confirmed"}]
                )
            except RuntimeError as exc:
                last_error = exc
                if "could not find mint" not in str(exc).casefold() or attempt == len(delays) - 1:
                    raise
        assert last_error is not None
        raise last_error

    async def check(self, mint: str) -> HolderConcentration:
        supply_result = await self.rpc.rpc(
            "getTokenSupply", [mint, {"commitment": "confirmed"}]
        )
        if not isinstance(supply_result, dict):
            raise RuntimeError("HOLDER GUARD: getTokenSupply invalid")
        supply_value = supply_result.get("value")
        if not isinstance(supply_value, dict) or supply_value.get("amount") is None:
            raise RuntimeError("HOLDER GUARD: supply indisponibil")
        total_supply = int(supply_value["amount"])
        if total_supply <= 0:
            raise RuntimeError("HOLDER GUARD: supply zero")

        largest_result = await self._largest_accounts(mint)
        if not isinstance(largest_result, dict):
            raise RuntimeError("HOLDER GUARD: getTokenLargestAccounts invalid")
        rows = largest_result.get("value")
        if not isinstance(rows, list) or not rows:
            raise RuntimeError("HOLDER GUARD: largest accounts indisponibile")

        rows = [row for row in rows if isinstance(row, dict)][
            : settings.holder_guard_largest_accounts_limit
        ]
        token_accounts = [str(row.get("address") or "") for row in rows]
        if not token_accounts or any(not address for address in token_accounts):
            raise RuntimeError("HOLDER GUARD: adresă token account invalidă")

        accounts_result = await self.rpc.rpc(
            "getMultipleAccounts",
            [
                token_accounts,
                {"encoding": "jsonParsed", "commitment": "confirmed"},
            ],
        )
        if not isinstance(accounts_result, dict):
            raise RuntimeError("HOLDER GUARD: getMultipleAccounts invalid")
        account_values = accounts_result.get("value")
        if not isinstance(account_values, list) or len(account_values) != len(rows):
            raise RuntimeError("HOLDER GUARD: owner resolution incompletă")

        balances_by_wallet: dict[str, int] = {}
        structural_raw = 0
        for row, account_value in zip(rows, account_values, strict=True):
            amount = self._raw_amount(row)
            if amount <= 0:
                continue
            owner = self._owner_from_account(account_value)
            try:
                on_curve = Pubkey.from_string(owner).is_on_curve()
            except Exception as exc:
                raise RuntimeError(f"HOLDER GUARD: owner pubkey invalid: {exc}") from exc
            if not on_curve:
                structural_raw += amount
                continue
            balances_by_wallet[owner] = balances_by_wallet.get(owner, 0) + amount

        if not balances_by_wallet:
            raise RuntimeError("HOLDER GUARD: niciun holder wallet verificabil")

        ranked = sorted(balances_by_wallet.values(), reverse=True)
        pct = lambda raw: raw / total_supply * 100.0
        single_pct = pct(ranked[0])
        top5_pct = pct(sum(ranked[:5]))
        top10_pct = pct(sum(ranked[:10]))
        structural_pct = structural_raw / total_supply * 100.0

        if single_pct > settings.holder_guard_max_single_wallet_pct:
            raise RuntimeError(
                f"HOLDER GUARD: single wallet {single_pct:.2f}% > "
                f"{settings.holder_guard_max_single_wallet_pct:.2f}%"
            )
        if top5_pct > settings.holder_guard_max_top5_wallets_pct:
            raise RuntimeError(
                f"HOLDER GUARD: top5 {top5_pct:.2f}% > "
                f"{settings.holder_guard_max_top5_wallets_pct:.2f}%"
            )
        if top10_pct > settings.holder_guard_max_top10_wallets_pct:
            raise RuntimeError(
                f"HOLDER GUARD: top10 {top10_pct:.2f}% > "
                f"{settings.holder_guard_max_top10_wallets_pct:.2f}%"
            )

        return HolderConcentration(
            single_wallet_pct=single_pct,
            top5_wallets_pct=top5_pct,
            top10_wallets_pct=top10_pct,
            wallets_seen=len(ranked),
            structural_supply_pct=structural_pct,
        )
