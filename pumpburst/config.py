from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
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
    paper_starting_balance_usd: float = Field(default=1000.0, gt=0)

    # Transcript strategy: wait for migration/graduation, then filter before BUY.
    strategy: Literal["TRANSCRIPT_MIGRATION", "LEGACY_BURST"] = "TRANSCRIPT_MIGRATION"
    launchpad: Literal["PUMPFUN", "METEORA", "BOTH"] = "BOTH"
    buy_amount_sol: float = Field(default=0.05, gt=0)
    slippage_pct: float = Field(default=15.0, ge=0)
    priority_fee_sol: float = Field(default=0.00005, ge=0)
    cooldown_seconds: float = Field(default=5.0, ge=0)
    monitor_interval_seconds: float = Field(default=5.0, gt=0)
    # Transcript says reject migrations that are already a few minutes old but
    # gives no exact threshold. 60s remains an explicit tunable implementation.
    migration_fresh_seconds: float = Field(default=60.0, gt=0)

    # Pre-buy anti-rug gate. It verifies sellability/authorities at entry, but a
    # developer can still dump or remove liquidity afterwards; ExitGuard below
    # is therefore mandatory for PAPER migration mode.
    prebuy_max_price_impact_pct: float = Field(default=5.0, ge=0, le=100)
    prebuy_min_roundtrip_pct: float = Field(default=80.0, ge=0, le=100)
    require_revoked_mint_authority: bool = True
    require_revoked_freeze_authority: bool = True

    # Holder concentration gate. Uses standard Solana RPC only and fails closed.
    # Pool/vault authorities are excluded before wallet concentration is scored.
    holder_guard_enabled: bool = True
    holder_guard_largest_accounts_limit: int = Field(default=20, ge=10, le=20)
    holder_guard_max_single_wallet_pct: float = Field(default=8.0, gt=0, le=100)
    holder_guard_max_top5_wallets_pct: float = Field(default=20.0, gt=0, le=100)
    holder_guard_max_top10_wallets_pct: float = Field(default=30.0, gt=0, le=100)

    # Post-buy migration ExitGuard. Defaults are intentionally defensive while
    # the strategy remains PAPER-only and are all tunable from .env.
    exit_guard_enabled: bool = True
    exit_guard_hard_stop_pct: float = Field(default=30.0, gt=0, le=100)
    exit_guard_hard_stop_confirmations: int = Field(default=2, ge=1, le=10)
    exit_guard_dead_return_pct: float = Field(default=80.0, gt=0, le=100)
    exit_guard_max_sell_impact_pct: float = Field(default=15.0, gt=0, le=100)
    exit_guard_trailing_activation_pct: float = Field(default=30.0, ge=0)
    exit_guard_trailing_drawdown_pct: float = Field(default=20.0, gt=0, le=100)
    exit_guard_big_winner_activation_pct: float = Field(default=100.0, ge=0)
    exit_guard_big_winner_drawdown_pct: float = Field(default=15.0, gt=0, le=100)
    # Anti-rug monitoring is faster only after a BUY; entry timing is unchanged.
    # 0-30s: 1s marks, 30-60s: 2s marks, then the normal monitor interval.
    exit_guard_fast_window_seconds: float = Field(default=60.0, gt=0)
    exit_guard_fastest_window_seconds: float = Field(default=30.0, gt=0)
    exit_guard_fastest_interval_seconds: float = Field(default=1.0, gt=0)
    exit_guard_fast_interval_seconds: float = Field(default=2.0, gt=0)
    # During the first minute, protect a modest early winner and treat a sudden
    # loss of sellability as a liquidity cliff. These are post-BUY rules only.
    exit_guard_early_trailing_activation_pct: float = Field(default=8.0, ge=0)
    exit_guard_early_trailing_drawdown_pp: float = Field(default=5.0, gt=0, le=100)
    exit_guard_early_max_sell_impact_pct: float = Field(default=5.0, gt=0, le=100)
    # Any winning position that stops making a meaningful executable-quote peak
    # for this long is closed 100% to avoid holding a stalled winner into a rugpull.
    exit_guard_profit_stall_seconds: float = Field(default=30.0, gt=0)
    # Ignore quote noise: a stall timer reset requires this many additional
    # percentage points of return above the last stall-reset peak.
    exit_guard_profit_peak_reset_min_pct: float = Field(default=1.0, ge=0)
    # Any position continuously below breakeven for this long is closed 100%.
    # This prevents small/medium losers from remaining open indefinitely while
    # the faster hard-stop/dead/liquidity rules still take precedence.
    exit_guard_loss_stall_seconds: float = Field(default=30.0, gt=0)
    exit_guard_unsellable_writeoff_seconds: float = Field(default=60.0, gt=0)
    exit_guard_mark_history_limit: int = Field(default=120, ge=10, le=2000)

    # Transcript scam filters.
    blacklisted_words: str = "scam,spacex,tesla,apple,google,microsoft,biden,obama,binance,coinbase"
    blacklisted_exact: str = "sol,soul,btc,eth,lp,test,airdrop"
    min_name_length: int = Field(default=2, ge=1)
    skip_duplicate_names: bool = True
    ascii_names_only: bool = False
    max_dev_tokens: int = Field(default=5, ge=0)
    require_dev_history: bool = True
    # Transcript developer check: more than five launches in the recent week.
    # If the public-RPC scan cannot cover this window completely and has not
    # already found > max_dev_tokens, the result is treated as inconclusive and
    # the entry is rejected (fail closed).
    dev_history_days: int = Field(default=7, ge=1)
    dev_history_scan_limit: int = Field(default=250, ge=20, le=1000)
    dev_history_page_size: int = Field(default=100, ge=20, le=1000)
    dev_history_batch_size: int = Field(default=20, ge=1, le=100)

    # Dedicated PumpPortal credentials. Actual values stay only in server .env.
    pumpportal_api_key: SecretStr | None = None
    pumpportal_wallet_public: str | None = None
    pumpportal_wallet_private: SecretStr | None = None
    pumpportal_ws_url: str = "wss://pumpportal.fun/api/data"
    pumpportal_trade_url: str = "https://pumpportal.fun/api/trade"
    pumpportal_service_fee_pct: float = Field(default=1.0, ge=0)

    # Free/standard Solana RPC path used by migration PAPER. Do not point these
    # at another bot's dedicated endpoint. Public RPC is development/PAPER only.
    solana_ws_url: str = "wss://api.mainnet-beta.solana.com"
    solana_http_url: str = "https://api.mainnet-beta.solana.com"
    solana_rpc_timeout_seconds: float = Field(default=10.0, gt=0)
    solana_rpc_batch_pause_seconds: float = Field(default=0.15, ge=0)
    metadata_program_id: str = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"

    # Jupiter is used for PAPER route quotes / marks and later Meteora execution.
    jupiter_api_key: SecretStr | None = None
    jupiter_api_url: str = "https://api.jup.ag"

    wrapped_sol_mint: str = "So11111111111111111111111111111111111111112"
    usdc_mint: str = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    usdt_mint: str = "Es9vMFrzaCERmJfrF4H2FYDFFh5bPvUihxK3SVmwmQ5"
    pump_program_id: str = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
    meteora_dbc_program_id: str = "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN"
    meteora_damm_v2_program_id: str = "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG"

    # SOL/USD conversion for the PAPER ledger.
    pyth_sol_usd_feed_id: str = "ef0d8b6fda2ceba41da15d4095d1da392a0d2f8ed0c6c7bc0f4cfac8c280b56d"
    pyth_hermes_url: str = "https://hermes.pyth.network"
    pyth_api_key: SecretStr | None = None
    sol_usd_cache_seconds: float = Field(default=5.0, gt=0)

    # PAPER execution bookkeeping. Slippage above is a tolerance, not forced loss.
    network_fee_usd: float = Field(default=0.005, ge=0)
    max_open_positions: int = Field(default=5, ge=1)
    db_path: str = "data/pumpburst-migration.sqlite3"

    # Legacy launch-burst settings are retained only so old tests/tools remain
    # loadable while the old runtime is kept as a fallback.
    trade_size_usd: float = Field(default=50.0, gt=0)
    protocol_fee_pct: float = Field(default=1.25, ge=0)
    default_buy_slippage_bps: float = Field(default=100.0, ge=0)
    default_sell_slippage_bps: float = Field(default=100.0, ge=0)
    default_latency_ms: int = Field(default=500, ge=0)
    priority_fee_usd: float = Field(default=0.010, ge=0)
    market_feed_enabled: bool = True
    entry_confirmations_required: int = Field(default=2, ge=1)
    min_buy_sell_ratio: float = Field(default=2.0, ge=1.0)
    max_entry_curve_impact_bps: float = Field(default=150.0, gt=0)
    pending_entry_expire_ms: int = Field(default=2000, ge=0)
    hard_stop_pct: float = Field(default=10.0, gt=0)
    trailing_activation_pct: float = Field(default=5.0, ge=0)
    trailing_drawdown_pct: float = Field(default=8.0, gt=0)
    max_hold_seconds: float = Field(default=120.0, gt=0)
    stale_exit_seconds: float = Field(default=30.0, gt=0)
    negative_momentum_confirmations: int = Field(default=2, ge=1)

    ui_host: str = "0.0.0.0"
    ui_port: int = Field(default=8093, ge=1, le=65535)
    demo: bool = False

    @field_validator("display_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    @property
    def blacklist_words_set(self) -> set[str]:
        return {item.strip().casefold() for item in self.blacklisted_words.split(",") if item.strip()}

    @property
    def blacklist_exact_set(self) -> set[str]:
        return {item.strip().casefold() for item in self.blacklisted_exact.split(",") if item.strip()}


def reveal_secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value is not None else None


settings = Settings()
