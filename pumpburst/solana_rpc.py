from __future__ import annotations

import asyncio
import base64
import struct
import time

import base58
from dataclasses import dataclass

import httpx
from solders.pubkey import Pubkey

from .config import settings


class SolanaRpcPermanentError(RuntimeError):
    """Non-retryable HTTP/provider rejection with response details."""


@dataclass(slots=True, frozen=True)
class TokenIdentity:
    mint: str
    name: str
    symbol: str
    decimals: int
    creator: str | None


def _read_borsh_string(data: bytes, offset: int) -> tuple[str, int]:
    if offset + 4 > len(data):
        raise ValueError("metadata string length missing")
    length = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if length > 10_000 or offset + length > len(data):
        raise ValueError("metadata string length invalid")
    value = data[offset : offset + length].decode("utf-8", errors="replace")
    return value.rstrip("\x00 ").strip(), offset + length


def parse_metaplex_metadata(data: bytes) -> tuple[str, str]:
    """Decode the stable MetadataV1 prefix: key, authorities, name, symbol."""
    if len(data) < 65:
        raise ValueError("Metaplex metadata account too short")
    offset = 1 + 32 + 32
    name, offset = _read_borsh_string(data, offset)
    symbol, _ = _read_borsh_string(data, offset)
    return name, symbol


class SolanaRpcClient:
    """Standard JSON-RPC client for migration PAPER; no paid indexer methods."""

    def __init__(self, http_url: str | None = None) -> None:
        self.http_url = http_url or settings.solana_http_url
        self._id = 0
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(4)
        self._dev_history_cache: dict[str, int | None] = {}
        self._creator_cache: dict[str, str | None] = {}

    @property
    def configured(self) -> bool:
        return bool(self.http_url)

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=settings.solana_rpc_timeout_seconds)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post(self, payload) -> object:
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                async with self._semaphore:
                    response = await self._http().post(self.http_url, json=payload)

                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    last_error = RuntimeError(
                        f"HTTP 429 rate limit; Retry-After={retry_after or 'absent'}"
                    )
                    if retry_after:
                        try:
                            delay = max(0.25, min(float(retry_after), 15.0))
                        except ValueError:
                            delay = min(1.0 * (2**attempt), 10.0)
                    else:
                        delay = min(1.0 * (2**attempt), 10.0)
                    await asyncio.sleep(delay)
                    continue

                if 400 <= response.status_code < 500:
                    detail = response.text[:500].replace("\n", " ").strip()
                    raise SolanaRpcPermanentError(
                        f"HTTP {response.status_code}: {detail or 'empty response body'}"
                    )

                response.raise_for_status()
                return response.json()
            except asyncio.CancelledError:
                raise
            except SolanaRpcPermanentError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt < 5:
                    await asyncio.sleep(min(0.5 * (2**attempt), 5.0))

        raise RuntimeError(f"Solana RPC unavailable: {last_error}")

    async def rpc(self, method: str, params) -> object:
        request_id = self._next_id()
        try:
            body = await self._post(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            )
        except Exception as exc:
            raise RuntimeError(f"Solana {method}: {exc}") from exc
        if not isinstance(body, dict):
            raise RuntimeError(f"Solana {method}: invalid response")
        if body.get("error"):
            raise RuntimeError(f"Solana {method}: {body['error']}")
        return body.get("result")

    async def transactions(self, signatures: list[str]) -> list[dict | None]:
        if not signatures:
            return []

        output: list[dict | None] = []
        # Public RPC providers often accept JSON-RPC batches but impose smaller
        # request-size limits than the protocol itself. Keep batches conservative.
        batch_size = min(settings.dev_history_batch_size, 10)

        for start in range(0, len(signatures), batch_size):
            chunk = signatures[start : start + batch_size]
            ids: list[int] = []
            payload = []
            for signature in chunk:
                request_id = self._next_id()
                ids.append(request_id)
                payload.append(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "method": "getTransaction",
                        "params": [
                            signature,
                            {
                                "encoding": "jsonParsed",
                                "commitment": "confirmed",
                                "maxSupportedTransactionVersion": 0,
                            },
                        ],
                    }
                )

            try:
                body = await self._post(payload)
            except Exception:
                # Some public providers reject larger JSON-RPC arrays even when
                # single getTransaction calls work. Fall back safely per tx.
                for signature in chunk:
                    try:
                        output.append(await self.transaction(signature))
                    except Exception:
                        output.append(None)
                if start + batch_size < len(signatures) and settings.solana_rpc_batch_pause_seconds:
                    await asyncio.sleep(settings.solana_rpc_batch_pause_seconds)
                continue

            if not isinstance(body, list):
                output.extend([None] * len(chunk))
            else:
                by_id = {
                    item.get("id"): item
                    for item in body
                    if isinstance(item, dict) and item.get("id") is not None
                }
                for request_id in ids:
                    item = by_id.get(request_id)
                    if not item or item.get("error"):
                        output.append(None)
                    else:
                        value = item.get("result")
                        output.append(value if isinstance(value, dict) else None)

            if start + batch_size < len(signatures) and settings.solana_rpc_batch_pause_seconds:
                await asyncio.sleep(settings.solana_rpc_batch_pause_seconds)

        return output

    async def transaction(self, signature: str) -> dict | None:
        result = await self.rpc(
            "getTransaction",
            [
                signature,
                {
                    "encoding": "jsonParsed",
                    "commitment": "confirmed",
                    "maxSupportedTransactionVersion": 0,
                },
            ],
        )
        return result if isinstance(result, dict) else None

    async def signatures_for_address(
        self, address: str, *, limit: int, before: str | None = None
    ) -> list[dict]:
        config: dict = {"limit": int(limit), "commitment": "confirmed"}
        if before:
            config["before"] = before
        result = await self.rpc("getSignaturesForAddress", [address, config])
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    @staticmethod
    def _is_creation(transaction: dict) -> bool:
        meta = transaction.get("meta") or {}
        logs = meta.get("logMessages") or []
        joined = "\n".join(str(item) for item in logs)
        pump_create = settings.pump_program_id in joined and (
            "Instruction: CreateV2" in joined or "Instruction: Create" in joined
        )
        meteora_create = settings.meteora_dbc_program_id in joined and (
            "Instruction: InitializeVirtualPool" in joined
            or "Instruction: InitializePool" in joined
        )
        return pump_create or meteora_create

    @staticmethod
    def _first_signer(transaction: dict) -> str | None:
        message = ((transaction.get("transaction") or {}).get("message") or {})
        keys = message.get("accountKeys") or []
        for item in keys:
            if isinstance(item, dict) and item.get("signer") and item.get("pubkey"):
                return str(item["pubkey"])
        if keys and isinstance(keys[0], str):
            return str(keys[0])
        return None

    @staticmethod
    def _pump_creator_from_creation(transaction: dict, mint: str) -> str | None:
        """Decode creator directly from Pump create instruction args.

        Official Pump create Borsh layout:
          discriminator[8] + name:string + symbol:string + uri:string + creator:pubkey
        The creator can differ from the transaction signer, so signer is not
        authoritative for modern Pump.fun creations.
        """
        discriminator = bytes([24, 30, 200, 40, 5, 28, 7, 119])
        message = ((transaction.get("transaction") or {}).get("message") or {})

        for instruction in message.get("instructions") or []:
            if not isinstance(instruction, dict):
                continue
            if str(instruction.get("programId") or "") != settings.pump_program_id:
                continue

            accounts = instruction.get("accounts") or []
            if not accounts or str(accounts[0]) != mint:
                continue

            encoded = instruction.get("data")
            if not isinstance(encoded, str) or not encoded:
                continue

            try:
                raw = base58.b58decode(encoded)
            except Exception:
                continue

            if not raw.startswith(discriminator):
                continue

            offset = len(discriminator)
            try:
                # name, symbol, uri are Borsh strings: u32 length + bytes
                for _ in range(3):
                    if offset + 4 > len(raw):
                        raise ValueError("Pump create string length missing")
                    length = struct.unpack_from("<I", raw, offset)[0]
                    offset += 4
                    if length > 100_000 or offset + length > len(raw):
                        raise ValueError("Pump create string invalid")
                    offset += length

                if offset + 32 > len(raw):
                    continue

                return str(Pubkey.from_bytes(raw[offset:offset + 32]))
            except Exception:
                continue

        return None

    @staticmethod
    def _meteora_creator_from_creation(transaction: dict, mint: str) -> str | None:
        """Decode DBC initialize account order: creator=2, base_mint=3.

        Both current SPL-token and Token-2022 DBC initialize instructions use
        config, pool_authority, creator, base_mint as their first four accounts.
        This avoids confusing an unrelated fee payer with the actual creator.
        """
        message = ((transaction.get("transaction") or {}).get("message") or {})
        for instruction in message.get("instructions") or []:
            if not isinstance(instruction, dict):
                continue
            if str(instruction.get("programId") or "") != settings.meteora_dbc_program_id:
                continue
            accounts = instruction.get("accounts") or []
            if len(accounts) < 4:
                continue
            if str(accounts[3]) == mint:
                return str(accounts[2])
        return None

    async def creator_for_mint(self, mint: str) -> str | None:
        if mint in self._creator_cache:
            return self._creator_cache[mint]

        # Public providers may reject limit=1000 even though Solana permits it.
        # Walk newest -> oldest in provider-safe pages. If we cannot reach the
        # creation region within the bounded scan, return None and fail closed.
        page_size = min(settings.dev_history_page_size, 100)
        # Pump.fun tokens can accumulate >500 transactions before migration.
        # This fallback runs only when the PumpPortal creator hint is missing.
        # Keep provider-safe 100-signature pages, but search up to 2,000 tx.
        max_pages = 20
        before: str | None = None
        oldest_page: list[dict] = []
        reached_oldest = False

        for _ in range(max_pages):
            rows = await self.signatures_for_address(mint, limit=page_size, before=before)
            if not rows:
                reached_oldest = True
                break
            oldest_page = rows
            if len(rows) < page_size:
                reached_oldest = True
                break
            before = str(rows[-1].get("signature") or "") or None
            if before is None:
                break
            await asyncio.sleep(0.05)

        if not oldest_page or not reached_oldest:
            self._creator_cache[mint] = None
            return None

        candidate_rows = [
            row
            for row in oldest_page[-32:]
            if row.get("signature") and row.get("err") is None
        ]
        signatures = [str(row["signature"]) for row in candidate_rows]
        transactions = await self.transactions(signatures)
        for transaction in reversed(transactions):
            if not transaction or not self._is_creation(transaction):
                continue
            creator = self._meteora_creator_from_creation(transaction, mint)
            if not creator:
                creator = self._pump_creator_from_creation(transaction, mint)
            if not creator:
                creator = self._first_signer(transaction)
            if creator:
                self._creator_cache[mint] = creator
                return creator

        self._creator_cache[mint] = None
        return None

    async def count_recent_token_creations(self, wallet: str) -> int | None:
        """Count launches in the transcript's recent history window.

        Returns None if the configured scan limit is reached before the whole
        time window is covered. That is intentionally fail-closed in the filter.
        """
        if wallet in self._dev_history_cache:
            return self._dev_history_cache[wallet]

        cutoff = int(time.time()) - settings.dev_history_days * 86_400
        count = 0
        scanned = 0
        before: str | None = None
        complete = False
        fetched_all = True

        while scanned < settings.dev_history_scan_limit:
            page_limit = min(
                settings.dev_history_page_size,
                settings.dev_history_scan_limit - scanned,
            )
            rows = await self.signatures_for_address(wallet, limit=page_limit, before=before)
            if not rows:
                complete = True
                break

            scanned += len(rows)
            signatures: list[str] = []
            reached_cutoff = False
            for row in rows:
                block_time = row.get("blockTime")
                if isinstance(block_time, (int, float)) and block_time < cutoff:
                    reached_cutoff = True
                    break
                if row.get("err") is None and row.get("signature"):
                    signatures.append(str(row["signature"]))

            transactions = await self.transactions(signatures)
            if any(item is None for item in transactions):
                fetched_all = False
            for transaction in transactions:
                if transaction and self._is_creation(transaction):
                    count += 1
                    if count > settings.max_dev_tokens:
                        self._dev_history_cache[wallet] = count
                        return count

            if reached_cutoff or len(rows) < page_limit:
                complete = True
                break
            before = str(rows[-1].get("signature") or "") or None
            if before is None:
                break

        result = count if complete and fetched_all else None
        self._dev_history_cache[wallet] = result
        return result

    async def _metaplex_name_symbol(self, mint: str) -> tuple[str, str] | None:
        metadata_program = Pubkey.from_string(settings.metadata_program_id)
        mint_pubkey = Pubkey.from_string(mint)
        metadata_pda, _ = Pubkey.find_program_address(
            [b"metadata", bytes(metadata_program), bytes(mint_pubkey)],
            metadata_program,
        )
        result = await self.rpc(
            "getAccountInfo",
            [str(metadata_pda), {"encoding": "base64", "commitment": "confirmed"}],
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
        name, symbol = parse_metaplex_metadata(raw)
        return (name, symbol) if name or symbol else None

    async def _token2022_name_symbol(self, mint: str) -> tuple[str, str] | None:
        result = await self.rpc(
            "getAccountInfo",
            [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}],
        )
        if not isinstance(result, dict):
            return None
        value = result.get("value") or {}
        data = value.get("data") if isinstance(value, dict) else None
        parsed = data.get("parsed") if isinstance(data, dict) else None
        info = parsed.get("info") if isinstance(parsed, dict) else None
        if not isinstance(info, dict):
            return None
        for extension in info.get("extensions") or []:
            if not isinstance(extension, dict):
                continue
            extension_name = str(
                extension.get("extension") or extension.get("type") or ""
            ).casefold().replace("_", "")
            if "tokenmetadata" not in extension_name:
                continue
            state = extension.get("state") or extension
            if not isinstance(state, dict):
                continue
            name = str(state.get("name") or "").rstrip("\x00 ").strip()
            symbol = str(state.get("symbol") or "").rstrip("\x00 ").strip()
            if name or symbol:
                return name, symbol
        return None

    async def token_decimals(self, mint: str) -> int:
        result = await self.rpc("getTokenSupply", [mint, {"commitment": "confirmed"}])
        if not isinstance(result, dict) or not isinstance(result.get("value"), dict):
            raise RuntimeError("getTokenSupply fără value")
        return int(result["value"]["decimals"])

    async def token_identity(
        self,
        mint: str,
        *,
        name_hint: str | None = None,
        symbol_hint: str | None = None,
        creator_hint: str | None = None,
    ) -> TokenIdentity:
        name = (name_hint or "").strip()
        symbol = (symbol_hint or "").strip()
        if not name or not symbol:
            metadata: tuple[str, str] | None = None
            try:
                metadata = await self._metaplex_name_symbol(mint)
            except Exception:
                metadata = None
            if metadata is None:
                try:
                    metadata = await self._token2022_name_symbol(mint)
                except Exception:
                    metadata = None
            if metadata:
                meta_name, meta_symbol = metadata
                name = name or meta_name
                symbol = symbol or meta_symbol
        if not name or not symbol:
            raise RuntimeError("token name/symbol metadata indisponibilă")

        decimals = await self.token_decimals(mint)
        creator = creator_hint or await self.creator_for_mint(mint)
        return TokenIdentity(
            mint=mint,
            name=name,
            symbol=symbol,
            decimals=decimals,
            creator=creator,
        )


solana_rpc_client = SolanaRpcClient()
