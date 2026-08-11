from __future__ import annotations

import asyncio
import base64
import json
import struct
from dataclasses import dataclass
from typing import Awaitable, Callable

import base58
import httpx
import websockets

from .config import settings

CREATE_EVENT_DISC = bytes([27, 114, 169, 77, 222, 235, 99, 118])
TRADE_EVENT_DISC = bytes([189, 219, 127, 211, 78, 230, 97, 238])
DEFAULT_PUBKEY = "11111111111111111111111111111111"


class BorshReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise ValueError("borsh buffer ended early")
        value = self.data[self.pos : self.pos + n]
        self.pos += n
        return value

    def u8(self) -> int:
        return self._take(1)[0]

    def bool(self) -> bool:
        return bool(self.u8())

    def u32(self) -> int:
        return struct.unpack("<I", self._take(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self._take(8))[0]

    def i64(self) -> int:
        return struct.unpack("<q", self._take(8))[0]

    def string(self) -> str:
        size = self.u32()
        return self._take(size).decode("utf-8", errors="replace")

    def pubkey(self) -> str:
        return base58.b58encode(self._take(32)).decode("ascii")


@dataclass(slots=True)
class PumpCreateEvent:
    name: str
    symbol: str
    uri: str
    mint: str
    bonding_curve: str
    user: str
    creator: str
    timestamp: int
    virtual_token_reserves: int
    virtual_sol_reserves: int
    real_token_reserves: int
    token_total_supply: int
    quote_mint: str

    @property
    def is_sol_paired(self) -> bool:
        return self.quote_mint in {DEFAULT_PUBKEY, settings.wrapped_sol_mint}


@dataclass(slots=True)
class PumpTradeEvent:
    mint: str
    sol_amount: int
    token_amount: int
    is_buy: bool
    user: str
    timestamp: int
    virtual_sol_reserves: int
    virtual_token_reserves: int
    real_sol_reserves: int
    real_token_reserves: int
    fee_basis_points: int
    creator_fee_basis_points: int

    @property
    def sol_amount_ui(self) -> float:
        return self.sol_amount / 1_000_000_000

    @property
    def price_sol(self) -> float:
        # Pump tokens use 6 decimals; SOL uses 9. Reserve ratio therefore needs
        # a 1e-3 scale factor to produce SOL per whole token.
        if self.virtual_token_reserves <= 0:
            return 0.0
        return (self.virtual_sol_reserves / self.virtual_token_reserves) * 1e-3


PumpEvent = PumpCreateEvent | PumpTradeEvent
EventCallback = Callable[[PumpEvent], Awaitable[None]]
StatusCallback = Callable[[str, str | None], None]


def _decode_create(payload: bytes) -> PumpCreateEvent:
    r = BorshReader(payload)
    name = r.string()
    symbol = r.string()
    uri = r.string()
    mint = r.pubkey()
    bonding_curve = r.pubkey()
    user = r.pubkey()
    creator = r.pubkey()
    timestamp = r.i64()
    virtual_token_reserves = r.u64()
    virtual_sol_reserves = r.u64()
    real_token_reserves = r.u64()
    token_total_supply = r.u64()
    _token_program = r.pubkey()
    _is_mayhem_mode = r.bool()
    _is_cashback_enabled = r.bool()
    quote_mint = r.pubkey()
    # virtual_quote_reserves follows; current SOL-paired events retain the
    # virtual_sol_reserves field we consume above.
    return PumpCreateEvent(
        name=name,
        symbol=symbol,
        uri=uri,
        mint=mint,
        bonding_curve=bonding_curve,
        user=user,
        creator=creator,
        timestamp=timestamp,
        virtual_token_reserves=virtual_token_reserves,
        virtual_sol_reserves=virtual_sol_reserves,
        real_token_reserves=real_token_reserves,
        token_total_supply=token_total_supply,
        quote_mint=quote_mint,
    )


def _decode_trade(payload: bytes) -> PumpTradeEvent:
    r = BorshReader(payload)
    mint = r.pubkey()
    sol_amount = r.u64()
    token_amount = r.u64()
    is_buy = r.bool()
    user = r.pubkey()
    timestamp = r.i64()
    virtual_sol_reserves = r.u64()
    virtual_token_reserves = r.u64()
    real_sol_reserves = r.u64()
    real_token_reserves = r.u64()
    _fee_recipient = r.pubkey()
    fee_basis_points = r.u64()
    _fee = r.u64()
    _creator = r.pubkey()
    creator_fee_basis_points = r.u64()
    return PumpTradeEvent(
        mint=mint,
        sol_amount=sol_amount,
        token_amount=token_amount,
        is_buy=is_buy,
        user=user,
        timestamp=timestamp,
        virtual_sol_reserves=virtual_sol_reserves,
        virtual_token_reserves=virtual_token_reserves,
        real_sol_reserves=real_sol_reserves,
        real_token_reserves=real_token_reserves,
        fee_basis_points=fee_basis_points,
        creator_fee_basis_points=creator_fee_basis_points,
    )


def decode_event_bytes(raw: bytes) -> PumpEvent | None:
    # emit_cpi! inner-instruction data can contain a short Anchor wrapper before
    # the event discriminator. Scan only the small prefix to avoid false hits.
    for offset in range(0, min(24, max(1, len(raw) - 7))):
        disc = raw[offset : offset + 8]
        payload = raw[offset + 8 :]
        try:
            if disc == CREATE_EVENT_DISC:
                return _decode_create(payload)
            if disc == TRADE_EVENT_DISC:
                return _decode_trade(payload)
        except (ValueError, struct.error):
            return None
    return None


def decode_program_data_logs(logs: list[str]) -> list[PumpEvent]:
    events: list[PumpEvent] = []
    for line in logs:
        if not line.startswith("Program data: "):
            continue
        try:
            raw = base64.b64decode(line.split(": ", 1)[1], validate=True)
        except Exception:
            continue
        event = decode_event_bytes(raw)
        if event is not None:
            events.append(event)
    return events


class PumpLogsListener:
    """Detects fresh Pump launches, then temporarily follows only those mints.

    A global Pump subscription is used only to spot create instructions. Each new
    mint receives its own logsSubscribe on the same WebSocket, so we do not fetch
    every Pump trade on mainnet.
    """

    def __init__(self, on_event: EventCallback, on_status: StatusCallback) -> None:
        self.on_event = on_event
        self.on_status = on_status
        self._command_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._tracked_mints: set[str] = set()
        self._mint_subscriptions: dict[str, int] = {}
        self._subscription_mints: dict[int, str | None] = {}
        self._pending_requests: dict[int, tuple[str, str | None]] = {}
        self._next_request_id = 10
        self._stop = asyncio.Event()

    async def track_mint(self, mint: str) -> None:
        if mint in self._tracked_mints:
            return
        self._tracked_mints.add(mint)
        await self._command_queue.put(("track", mint))

    async def untrack_mint(self, mint: str) -> None:
        self._tracked_mints.discard(mint)
        await self._command_queue.put(("untrack", mint))

    async def stop(self) -> None:
        self._stop.set()
        await self._command_queue.put(("stop", ""))

    def _new_id(self) -> int:
        self._next_request_id += 1
        return self._next_request_id

    async def _send_subscribe(self, ws, pubkey: str, mint: str | None) -> None:
        request_id = self._new_id()
        self._pending_requests[request_id] = ("subscribe", mint)
        await ws.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "logsSubscribe",
                    "params": [{"mentions": [pubkey]}, {"commitment": "confirmed"}],
                }
            )
        )

    async def _send_unsubscribe(self, ws, mint: str) -> None:
        subscription_id = self._mint_subscriptions.pop(mint, None)
        if subscription_id is None:
            return
        self._subscription_mints.pop(subscription_id, None)
        request_id = self._new_id()
        self._pending_requests[request_id] = ("unsubscribe", mint)
        await ws.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "logsUnsubscribe",
                    "params": [subscription_id],
                }
            )
        )

    async def _sender(self, ws) -> None:
        while not self._stop.is_set():
            command, mint = await self._command_queue.get()
            if command == "stop":
                return
            if command == "track" and mint in self._tracked_mints and mint not in self._mint_subscriptions:
                await self._send_subscribe(ws, mint, mint)
            elif command == "untrack":
                await self._send_unsubscribe(ws, mint)

    @staticmethod
    def _looks_like_create(logs: list[str]) -> bool:
        return any("Instruction: Create" in line for line in logs)

    @staticmethod
    def _looks_like_trade(logs: list[str]) -> bool:
        return any(
            marker in line
            for line in logs
            for marker in ("Instruction: Buy", "Instruction: Sell", "Instruction: BuyExact")
        )

    async def _fetch_transaction_events(self, signature: str) -> list[PumpEvent]:
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getTransaction",
            "params": [
                signature,
                {
                    "commitment": "confirmed",
                    "encoding": "json",
                    "maxSupportedTransactionVersion": 0,
                },
            ],
        }
        for attempt in range(4):
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.post(settings.solana_http_url, json=request)
                    if response.status_code == 429:
                        await asyncio.sleep(0.25 * (attempt + 1))
                        continue
                    response.raise_for_status()
                    result = response.json().get("result")
            except Exception:
                if attempt == 3:
                    raise
                await asyncio.sleep(0.15 * (attempt + 1))
                continue

            if result is None:
                await asyncio.sleep(0.12 * (attempt + 1))
                continue

            message = result.get("transaction", {}).get("message", {})
            account_keys = list(message.get("accountKeys") or [])
            meta = result.get("meta") or {}
            loaded = meta.get("loadedAddresses") or {}
            account_keys.extend(loaded.get("writable") or [])
            account_keys.extend(loaded.get("readonly") or [])
            normalized_keys = [item.get("pubkey") if isinstance(item, dict) else item for item in account_keys]

            events: list[PumpEvent] = []
            for group in meta.get("innerInstructions") or []:
                for instruction in group.get("instructions") or []:
                    data = instruction.get("data")
                    program_index = instruction.get("programIdIndex")
                    if data is None or program_index is None:
                        continue
                    if not (0 <= int(program_index) < len(normalized_keys)):
                        continue
                    if normalized_keys[int(program_index)] != settings.pump_program_id:
                        continue
                    try:
                        decoded = base58.b58decode(data)
                    except Exception:
                        continue
                    event = decode_event_bytes(decoded)
                    if event is not None:
                        events.append(event)
            return events
        return []

    async def _dispatch_notification(self, subscription_id: int, value: dict) -> None:
        if value.get("err") is not None:
            return
        signature = value.get("signature")
        logs = value.get("logs") or []
        if not signature:
            return

        mint_scope = self._subscription_mints.get(subscription_id)
        if mint_scope is None and not self._looks_like_create(logs):
            return
        if mint_scope is not None and not self._looks_like_trade(logs):
            return

        events = decode_program_data_logs(logs)
        if not events:
            events = await self._fetch_transaction_events(signature)

        for event in events:
            if isinstance(event, PumpCreateEvent):
                if not event.is_sol_paired:
                    continue
                await self.track_mint(event.mint)
                await self.on_event(event)
            elif isinstance(event, PumpTradeEvent):
                if mint_scope is not None and event.mint != mint_scope:
                    continue
                await self.on_event(event)

    async def _run_connection(self) -> None:
        self._mint_subscriptions.clear()
        self._subscription_mints.clear()
        self._pending_requests.clear()
        async with websockets.connect(
            settings.solana_ws_url,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=5,
            max_size=4_000_000,
        ) as ws:
            self.on_status("connected", None)
            await self._send_subscribe(ws, settings.pump_program_id, None)
            # Restore tracked mints after reconnect.
            for mint in sorted(self._tracked_mints):
                await self._send_subscribe(ws, mint, mint)

            sender = asyncio.create_task(self._sender(ws))
            try:
                async for raw in ws:
                    message = json.loads(raw)
                    if "id" in message and message.get("id") in self._pending_requests:
                        request_id = int(message["id"])
                        action, mint = self._pending_requests.pop(request_id)
                        if action == "subscribe" and "result" in message:
                            sub_id = int(message["result"])
                            self._subscription_mints[sub_id] = mint
                            if mint is not None:
                                self._mint_subscriptions[mint] = sub_id
                        continue

                    if message.get("method") != "logsNotification":
                        continue
                    params = message.get("params") or {}
                    subscription_id = params.get("subscription")
                    value = (params.get("result") or {}).get("value") or {}
                    if subscription_id is None:
                        continue
                    await self._dispatch_notification(int(subscription_id), value)
                    if self._stop.is_set():
                        break
            finally:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                await self._run_connection()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.on_status("disconnected", f"{type(exc).__name__}: {exc}")
                if self._stop.is_set():
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 15.0)
        self.on_status("stopped", None)
