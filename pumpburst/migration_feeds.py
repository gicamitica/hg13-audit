from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import base58
import websockets
from solders.pubkey import Pubkey

from .config import reveal_secret, settings
from .solana_rpc import SolanaRpcClient
from .timeutil import now_utc

UTC = timezone.utc

METEORA_DAMM_V1_DISCRIMINATOR = hashlib.sha256(
    b"global:migrate_meteora_damm"
).digest()[:8]
METEORA_DAMM_V2_DISCRIMINATOR = hashlib.sha256(
    b"global:migration_damm_v2"
).digest()[:8]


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


@dataclass(slots=True, frozen=True)
class MeteoraMigrationContext:
    virtual_pool: str
    mint: str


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


def _instruction_data_bytes(instruction: dict) -> bytes | None:
    data = instruction.get("data")
    if not isinstance(data, str) or not data:
        return None
    try:
        return base58.b58decode(data)
    except Exception:
        return None


def extract_meteora_context(
    transaction: dict, logs: list[str]
) -> MeteoraMigrationContext | None:
    """Decode the exact DBC migration instruction using Anchor discriminators.

    DAMM v1 MigrateMeteoraDammCtx:
      account 0 = virtual_pool, account 7 = token_a_mint (base mint)
    DAMM v2 MigrateDammV2Ctx:
      account 0 = virtual_pool, account 13 = base_mint

    A migration transaction can contain several DBC instructions. Program ID
    alone is therefore insufficient: reading account 7/13 from the first DBC
    instruction can misclassify another account (including System Program) as
    the token mint. Match the 8-byte Anchor discriminator before reading layout.
    """
    expected: list[tuple[bytes, int]] = []
    if any("Instruction: MigrateMeteoraDamm" in line for line in logs):
        expected.append((METEORA_DAMM_V1_DISCRIMINATOR, 7))
    if any("Instruction: MigrationDammV2" in line for line in logs):
        expected.append((METEORA_DAMM_V2_DISCRIMINATOR, 13))
    if not expected:
        return None

    message = ((transaction.get("transaction") or {}).get("message") or {})
    for instruction in message.get("instructions") or []:
        if not isinstance(instruction, dict):
            continue
        if str(instruction.get("programId") or "") != settings.meteora_dbc_program_id:
            continue
        raw_data = _instruction_data_bytes(instruction)
        if raw_data is None:
            continue

        for discriminator, mint_index in expected:
            if not raw_data.startswith(discriminator):
                continue
            accounts = instruction.get("accounts") or []
            if len(accounts) <= mint_index:
                continue
            virtual_pool = str(accounts[0]).strip()
            mint = str(accounts[mint_index]).strip()
            if virtual_pool and mint:
                return MeteoraMigrationContext(virtual_pool=virtual_pool, mint=mint)
    return None


class PumpPortalMigrationFeed:
    """Free PumpPortal creation + migration streams on one websocket.

    New-token events are cache-only and never become strategy events. The cache
    is persisted locally so creator/name/symbol hints survive PumpBurst restarts.
    The strategy still starts only when subscribeMigration emits the later event.
    """

    MAX_TOKEN_HINTS = 50_000
    CACHE_FILENAME = "pumpportal-token-hints.json"

    def __init__(self, on_event, on_status) -> None:
        self.on_event = on_event
        self.on_status = on_status
        self._token_hints: dict[str, PumpTokenHint] = {}
        self._cache_path = Path(settings.db_path).parent / self.CACHE_FILENAME
        self._load_token_hints()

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

    def _load_token_hints(self) -> None:
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        for mint, value in raw.items():
            if not isinstance(mint, str) or not isinstance(value, dict):
                continue
            self._token_hints[mint] = PumpTokenHint(
                name=(str(value["name"]).strip() if value.get("name") else None),
                symbol=(str(value["symbol"]).strip() if value.get("symbol") else None),
                creator=(str(value["creator"]).strip() if value.get("creator") else None),
            )
        while len(self._token_hints) > self.MAX_TOKEN_HINTS:
            self._token_hints.pop(next(iter(self._token_hints)))

    def _persist_token_hints(self) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(self._cache_path.suffix + ".tmp")
            payload = {mint: asdict(hint) for mint, hint in self._token_hints.items()}
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            tmp.replace(self._cache_path)
        except Exception:
            # Persistence must never disconnect the live PumpPortal feed.
            return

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
        self._persist_token_hints()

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

    # Anchor discriminator (8) + VolatilityTracker (64) + config pubkey (32).
    # PoolState then stores creator (32) followed by base_mint (32).
    POOL_CREATOR_OFFSET = 8 + 64 + 32
    POOL_BASE_MINT_OFFSET = POOL_CREATOR_OFFSET + 32
    POOL_IDENTITY_END = POOL_BASE_MINT_OFFSET + 32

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

    async def pool_identity(self, virtual_pool: str) -> tuple[str, str] | None:
        result = await self.rpc.rpc(
            "getAccountInfo",
            [virtual_pool, {"encoding": "base64", "commitment": "confirmed"}],
        )
        if not isinstance(result, dict):
            return None
        value = result.get("value")
        if not isinstance(value, dict):
            return None
        encoded = value.get("data")
        if not isinstance(encoded, list) or not encoded:
            return None
        raw = base64.b64decode(str(encoded[0]))
        if len(raw) < self.POOL_IDENTITY_END:
            return None

        creator = str(
            Pubkey.from_bytes(
                raw[self.POOL_CREATOR_OFFSET : self.POOL_BASE_MINT_OFFSET]
            )
        )
        base_mint = str(
            Pubkey.from_bytes(raw[self.POOL_BASE_MINT_OFFSET : self.POOL_IDENTITY_END])
        )
        return creator, base_mint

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

                        context = extract_meteora_context(transaction, logs)
                        if context is None:
                            continue
                        identity = await self.pool_identity(context.virtual_pool)
                        if identity is None:
                            continue
                        creator, pool_base_mint = identity
                        if pool_base_mint != context.mint:
                            continue

                        await self.on_event(
                            MigrationEvent(
                                source="METEORA",
                                mint=pool_base_mint,
                                signature=str(signature),
                                occurred_utc=_event_time(transaction.get("blockTime")),
                                pool_address=context.virtual_pool,
                                creator=creator,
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
