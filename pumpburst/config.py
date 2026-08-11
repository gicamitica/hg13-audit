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
    paper_starting_balance_usd: float | None = Field(default=None, gt=0)

    # Configurable because venue fees can change. This is the bootstrap default.
    protocol_fee_pct: float = Field(default=1.25, ge=0)
    default_buy_slippage_bps: float = Field(default=100.0, ge=0)
    default_sell_slippage_bps: float = Field(default=100.0, ge=0)
    default_latency_ms: int = Field(default=500, ge=0)
    network_fee_usd: float = Field(default=0.005, ge=0)
    priority_fee_usd: float = Field(default=0.010, ge=0)

    ui_host: str = "0.0.0.0"
    ui_port: int = Field(default=8091, ge=1, le=65535)
    demo: bool = False

    @field_validator("display_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value


settings = Settings()
