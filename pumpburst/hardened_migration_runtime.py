from __future__ import annotations

from .config import settings
from .holder_guard import HolderConcentration, HolderConcentrationGuard
from .migration_feeds import MigrationEvent
from .models import LaunchView
from .safe_migration_runtime import SafeMigrationRuntime
from .solana_rpc import TokenIdentity


class HardenedMigrationRuntime(SafeMigrationRuntime):
    """Safe migration runtime plus fail-closed pre-BUY holder concentration."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.holder_guard = HolderConcentrationGuard(self.rpc)
        self._holder_checks: dict[str, HolderConcentration] = {}

    async def _prebuy_risk_check(self, mint: str, identity: TokenIdentity):
        if settings.holder_guard_enabled:
            holder = await self.holder_guard.check(mint)
            self._holder_checks[mint] = holder
        else:
            self._holder_checks.pop(mint, None)
        return await super()._prebuy_risk_check(mint, identity)

    async def _paper_buy(
        self, view: LaunchView, identity: TokenIdentity, event: MigrationEvent
    ) -> None:
        try:
            await super()._paper_buy(view, identity, event)
            holder = self._holder_checks.get(event.mint)
            if holder is None:
                return

            # The entry was committed by SafeMigrationRuntime. Add only audit
            # metadata; do not alter quantities, pricing, timing or ExitGuard.
            for position in self.state.open_positions.values():
                if position.mint != event.mint:
                    continue
                position.metadata.update(
                    {
                        "holder_guard_single_wallet_pct": holder.single_wallet_pct,
                        "holder_guard_top5_wallets_pct": holder.top5_wallets_pct,
                        "holder_guard_top10_wallets_pct": holder.top10_wallets_pct,
                        "holder_guard_wallets_seen": holder.wallets_seen,
                        "holder_guard_structural_supply_pct": holder.structural_supply_pct,
                    }
                )
                if self.state.store is not None:
                    self.state.store.save_position(position)
                break

            view.reason += (
                f" | HOLDER GUARD PASS single={holder.single_wallet_pct:.1f}%"
                f" top5={holder.top5_wallets_pct:.1f}%"
                f" top10={holder.top10_wallets_pct:.1f}%"
            )
            self.state.upsert_launch(view)
        finally:
            self._holder_checks.pop(event.mint, None)
