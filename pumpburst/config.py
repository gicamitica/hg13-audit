from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PUMPBURST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mode: Literal["PAPER", "LIVE"] = "PAPER"
    display_timezone: str = "Europe/Bucharest"
    trade_size_usd: float = Field(default=50.0, gt=0)
    paper_starting_balance_usd: float = Field(default=1000.0, gt=0)

    # Pump.fun bonding-curve cost model. Venue fee remains configurable because
    # Pump can change its smart-contract fee schedule.
    protocol_fee_pct: float = Field(default=1.25, ge=0)
    default_buy_slippage_bps: float = Field(default=100.0, ge=0)
    default_sell_slippage_bps: float = Field(default=100.0, ge=0)
    default_latency_ms: int = Field(default=500, ge=0)
    network_fee_usd: float = Field(default=0.005, ge=0)
    priority_fee_usd: float = Field(default=0.010, ge=0)

    # Real Pump.fun/Solana market feed. Public Solana RPC is only the PAPER
    # bootstrap default; a dedicated endpoint can be injected later via .env.
    market_feed_enabled: bool = True
    solana_ws_url: str = "wss://api.mainnet-beta.solana.com"
    solana_http_url: str = "https://api.mainnet-beta.solana.com"
    pump_program_id: str = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
    wrapped_sol_mint: str = "So11111111111111111111111111111111111111112"

    # SOL/USD conversion for USD-denominated PAPER accounting.
    pyth_sol_usd_feed_id: str = "ef0d8b6fda2ceba41da15d4095d1da392a0d2f8ed0c6c7bc0f4cfac8c280b56d"
    pyth_hermes_url: str = "https://hermes.pyth.network"
    pyth_api_key: str | None = None
    sol_usd_cache_seconds: float = Field(default=5.0, gt=0)

    # ENTRY quality gates learned from the first PAPER batch. A burst must stay
    # qualified across more than one event, buyers must dominate sell flow, and
    # a $50 order is rejected when its own curve impact is already too expensive.
    entry_confirmations_required: int = Field(default=2, ge=1)
    min_buy_sell_ratio: float = Field(default=2.0, ge=1.0)
    max_entry_curve_impact_bps: float = Field(default=150.0, gt=0)
    pending_entry_expire_ms: int = Field(default=2000, ge=0)

    # PAPER portfolio / exit safeguards. Bootstrap thresholds remain tunable
    # from the PAPER dataset; the exit loop itself is deterministic.
    max_open_positions: int = Field(default=5, ge=1)
    hard_stop_pct: float = Field(default=10.0, gt=0)
    trailing_activation_pct: float = Field(default=5.0, ge=0)
    trailing_drawdown_pct: float = Field(default=8.0, gt=0)
    max_hold_seconds: float = Field(default=120.0, gt=0)
    stale_exit_seconds: float = Field(default=30.0, gt=0)
    negative_momentum_confirmations: int = Field(default=2, ge=1)

    db_path: str = "data/pumpburst.sqlite3"

    ui_host: str = "0.0.0.0"
    ui_port: int = Field(default=8093, ge=1, le=65535)
    demo: bool = False

    @field_validator("display_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value


settings = Settings()
