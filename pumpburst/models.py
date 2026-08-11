from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum


class Decision(StrEnum):
    WATCH = "WATCH"
    SELECT = "SELECT"
    REJECT = "REJECT"


class MomentumState(StrEnum):
    BUILDING = "BUILDING"
    CONTINUE = "CONTINUE"
    EXHAUSTING = "EXHAUSTING"
    REVERSAL = "REVERSAL"


@dataclass(slots=True)
class LaunchView:
    mint: str
    symbol: str
    name: str
    launch_utc: datetime
    launch_local: datetime
    age_ms: int = 0
    price_change_pct: float = 0.0
    trades_per_sec: float = 0.0
    buy_sol_per_sec: float = 0.0
    sell_sol_per_sec: float = 0.0
    net_flow_sol_per_sec: float = 0.0
    price_velocity_pct_s: float = 0.0
    price_acceleration_pct_s2: float = 0.0
    decision: Decision = Decision.WATCH
    reason: str = "collecting first samples"
    source: str = "PUMPFUN"
    creator: str | None = None
    dev_token_count: int | None = None
    migration_signature: str | None = None
    pool_address: str | None = None

    def as_json(self) -> dict:
        value = asdict(self)
        value["launch_utc"] = self.launch_utc.isoformat(timespec="milliseconds")
        value["launch_local"] = self.launch_local.isoformat(timespec="milliseconds")
        value["decision"] = self.decision.value
        return value


@dataclass(slots=True)
class ExecutionQuote:
    side: str
    reference_price: float
    fill_price: float
    slippage_bps: float
    latency_ms: int
    protocol_fee_pct: float
    network_fee_usd: float
    priority_fee_usd: float


@dataclass(slots=True)
class Position:
    position_id: str
    mint: str
    symbol: str
    opened_utc: datetime
    opened_local: datetime
    entry_reference_price: float
    entry_fill_price: float
    quantity: float
    wallet_budget_usd: float
    traded_notional_usd: float
    protocol_fee_usd: float
    network_fee_usd: float
    priority_fee_usd: float
    entry_slippage_bps: float
    latency_ms: int
    metadata: dict = field(default_factory=dict)


@dataclass(slots=True)
class ClosedTrade:
    position_id: str
    mint: str
    symbol: str
    opened_utc: datetime
    closed_utc: datetime
    opened_local: datetime
    closed_local: datetime
    quantity: float
    entry_fill_price: float
    exit_reference_price: float
    exit_fill_price: float
    gross_exit_usd: float
    exit_protocol_fee_usd: float
    exit_network_fee_usd: float
    exit_priority_fee_usd: float
    net_exit_usd: float
    total_entry_cost_usd: float
    pnl_usd: float
    return_pct: float
    exit_slippage_bps: float
    exit_reason: str
    hold_ms: int
    audit: dict = field(default_factory=dict)

    def as_json(self) -> dict:
        value = asdict(self)
        for key in ("opened_utc", "closed_utc", "opened_local", "closed_local"):
            value[key] = value[key].isoformat(timespec="milliseconds")
        return value
