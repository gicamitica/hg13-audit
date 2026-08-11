from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone

import websockets

from .config import reveal_secret, settings
from .solana_rpc import SolanaRpcClient
from .timeutil import now_utc

UTC = timezone.utc


@dataclass(slots=True, frozen=True)
class MigrationEvent:
    source: str
    mint: str
    signature: str
    occurred_utc: datetime
    pool_address: str | None = None
    creator: str | None = None
    name: str | None = None
    symbol: str | None = None


@dataclass(slots=True, frozen=True)
class PumpTokenHint:
    name: str | None = None
    symbol: str | None = None
    creator: str | None = None


def _event_time(value) -> datetime:
    if value is None:
        return now_utc()
    try:
        numeric = float(value)
        if numeric > 10_000_000_000:
            numeric /= 1000.0
        return datetime.fromtimestamp(numeric, tz=UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return now_utc()


def extract_meteora_mint(transaction: dict) -> str | None:
    """Pick the migrated base mint while ignoring quote and newly-created LP mints."""
    meta = transaction.get("meta") or {}
    post = meta.get("postTokenBalances") or []
    pre = meta.get("preTokenBalances") or []
    excluded = {settings.wrapped_sol_mint, settings.usdc_mint, settings.usdt_mint}
    post_mints = {
        str(item.get("mint"))
        for item in post
        if item.get("mint") and item.get("mint") not in excluded
    }
    pre_mints = {
        str(item.get("mint"))
        for item in pre
        if item.get("mint") and item.get("mint") not in excluded
    }
    persisted = sorted(post_mints & pre_mints)
    if len(persisted) == 1:
        return persisted[0]
    if len(post_mints) == 1:
        return next(iter(post_mints))
    return None


class PumpPortalMigrationFeed:
    """Free PumpPortal creation + migration streams on one websocket.

    New-token events are used only as a short-lived metadata/creator cache. They
    never become strategy events and can never trigger an entry. The strategy
    still starts only when subscribeMigration emits the later migration event.
    """

    MAX_TOKEN_HINTS = 50_000

    def __init__(self, on_event, on_status) -> None:
        self.on_event = on_event
        self.on_status = on_status
        self._token_hints: dict[str, PumpTokenHint] = {}

    @property
    def configured(self) -> bool:
        return bool(reveal_secret(settings.pumpportal_api_key))

    def endpoint(self) -> str:
        api_key = reveal_secret(settings.pumpportal_api_key)
        if not api_key:
            raise RuntimeError("PUMPBURST_PUMPPORTAL_API_KEY lipsește")
        separator = "&" if "?" in settings.pumpportal_ws_url else "?"
        return f"{settings.pumpportal_ws_url}{separator}api-key={api_key}"

    @staticmethod
    def is_creation_message(message: dict) -> bool:
        return str(message.get("txType") or "").casefold() == "create"

    def remember_creation(self, message: dict) -> None:
        mint = str(message.get("mint") or "").strip()
        if not mint:
            return
        creator = message.get("creator") or message.get("traderPublicKey")
        self._token_hints[mint] = PumpTokenHint(
            name=(str(message["name"]).strip() if message.get("name") else None),
            symbol=(str(message["symbol"]).strip() if message.get("symbol") else None),
            creator=(str(creator).strip() if creator else None),
        )
        while len(self._token_hints) > self.MAX_TOKEN_HINTS:
            self._token_hints.pop(next(iter(self._token_hints)))

    def migration_event(self, message: dict) -> MigrationEvent | None:
        mint = str(message.get("mint") or "").strip()
        signature = str(
            message.get("signature")
            or message.get("txSignature")
            or message.get("transactionSignature")
            or ""
        ).strip()
        if not mint or not signature:
            return None

        hint = self._token_hints.get(mint, PumpTokenHint())
        creator = message.get("creator") or hint.creator
        name = message.get("name") or hint.name
        symbol = message.get("symbol") or hint.symbol
        return MigrationEvent(
            source="PUMPFUN",
            mint=mint,
            signature=signature,
            occurred_utc=_event_time(message.get("timestamp") or message.get("blockTime")),
            pool_address=(
                str(message.get("pool") or message.get("poolAddress"))
                if message.get("pool") or message.get("poolAddress")
                else None
            ),
            creator=(str(creator).strip() if creator else None),
            name=(str(name).strip() if name else None),
            symbol=(str(symbol).strip() if symbol else None),
        )

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(
                    self.endpoint(),
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                ) as ws:
                    # PumpPortal explicitly supports multiple subscriptions on a
                    # single websocket. Both creation and migration streams are
                    # free; creation is cache-only and never enters the strategy.
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    self.on_status("PUMPFUN", "connected", None)
                    backoff = 1.0
                    async for raw in ws:
                        message = json.loads(raw)
                        if not isinstance(message, dict) or not message.get("mint"):
                            continue
                        if self.is_creation_message(message):
                            self.remember_creation(message)
                            continue
                        event = self.migration_event(message)
                        if event is not None:
                            await self.on_event(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.on_status(
                    "PUMPFUN", "disconnected", f"{type(exc).__name__}: {exc}"
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 15.0)


class MeteoraMigrationFeed:
    """Meteora DBC graduation detector using standard Solana PubSub + RPC."""

    MIGRATION_MARKERS = (
        "Instruction: MigrateMeteoraDamm",
        "Instruction: MigrationDammV2",
    )

    def __init__(self, rpc: SolanaRpcClient, on_event, on_status) -> None:
        self.rpc = rpc
        self.on_event = on_event
        self.on_status = on_status
        self._request_id = 1

    @property
    def configured(self) -> bool:
        return bool(settings.solana_ws_url and self.rpc.configured)

    def endpoint(self) -> str:
        if not settings.solana_ws_url:
            raise RuntimeError("PUMPBURST_SOLANA_WS_URL lipsește")
        return settings.solana_ws_url

    @classmethod
    def looks_like_migration(cls, logs: list[str]) -> bool:
        return any(marker in line for line in logs for marker in cls.MIGRATION_MARKERS)

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(
                    self.endpoint(),
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                ) as ws:
                    self._request_id += 1
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": self._request_id,
                                "method": "logsSubscribe",
                                "params": [
                                    {"mentions": [settings.meteora_dbc_program_id]},
                                    {"commitment": "confirmed"},
                                ],
                            }
                        )
                    )
                    self.on_status("METEORA", "connected", None)
                    backoff = 1.0
                    async for raw in ws:
                        message = json.loads(raw)
                        if message.get("method") != "logsNotification":
                            continue
                        value = (
                            ((message.get("params") or {}).get("result") or {}).get("value")
                            or {}
                        )
                        if value.get("err") is not None:
                            continue
                        logs = value.get("logs") or []
                        signature = value.get("signature")
                        if not signature or not self.looks_like_migration(logs):
                            continue
                        transaction = await self.rpc.transaction(str(signature))
                        if not transaction:
                            continue
                        mint = extract_meteora_mint(transaction)
                        if not mint:
                            continue
                        await self.on_event(
                            MigrationEvent(
                                source="METEORA",
                                mint=mint,
                                signature=str(signature),
                                occurred_utc=_event_time(transaction.get("blockTime")),
                            )
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.on_status(
                    "METEORA", "disconnected", f"{type(exc).__name__}: {exc}"
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 15.0)
