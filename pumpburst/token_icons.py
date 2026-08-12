from __future__ import annotations

import asyncio
import base64
import struct
import time
from urllib.parse import urlparse

import httpx
from solders.pubkey import Pubkey

from .config import settings
from .solana_rpc import SolanaRpcClient, solana_rpc_client


def _read_borsh_string(data: bytes, offset: int) -> tuple[str, int]:
    if offset + 4 > len(data):
        raise ValueError("metadata string length missing")
    length = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if length > 10_000 or offset + length > len(data):
        raise ValueError("metadata string length invalid")
    value = data[offset : offset + length].decode("utf-8", errors="replace")
    return value.rstrip("\x00 ").strip(), offset + length


def parse_metaplex_uri(data: bytes) -> str | None:
    """Read the URI from the stable MetadataV1 prefix.

    Layout prefix: key(1), update_authority(32), mint(32), name, symbol, uri.
    This parser is display-only and does not participate in trading decisions.
    """
    if len(data) < 65:
        return None
    offset = 1 + 32 + 32
    _, offset = _read_borsh_string(data, offset)
    _, offset = _read_borsh_string(data, offset)
    uri, _ = _read_borsh_string(data, offset)
    return uri or None


def normalize_content_url(value: str | None) -> str | None:
    raw = (value or "").strip().rstrip("\x00")
    if not raw:
        return None
    if raw.startswith("ipfs://"):
        path = raw[7:].lstrip("/")
        if path.startswith("ipfs/"):
            path = path[5:]
        return f"https://ipfs.io/ipfs/{path}" if path else None
    if raw.startswith("ar://"):
        path = raw[5:].lstrip("/")
        return f"https://arweave.net/{path}" if path else None
    parsed = urlparse(raw)
    if parsed.scheme in {"https", "http"} and parsed.netloc:
        return raw
    return None


class TokenIconResolver:
    """Resolve token images for the UI without changing trading/runtime logic."""

    def __init__(self, rpc: SolanaRpcClient = solana_rpc_client) -> None:
        self.rpc = rpc
        self._client: httpx.AsyncClient | None = None
        self._cache: dict[str, tuple[float, str | None]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.positive_ttl = 6 * 60 * 60
        self.negative_ttl = 5 * 60

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=5.0, follow_redirects=True)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _metadata_uri(self, mint: str) -> str | None:
        metadata_program = Pubkey.from_string(settings.metadata_program_id)
        mint_pubkey = Pubkey.from_string(mint)
        metadata_pda, _ = Pubkey.find_program_address(
            [b"metadata", bytes(metadata_program), bytes(mint_pubkey)],
            metadata_program,
        )
        result = await self.rpc.rpc(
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
        return parse_metaplex_uri(raw)

    async def _resolve_uncached(self, mint: str) -> str | None:
        try:
            metadata_uri = normalize_content_url(await self._metadata_uri(mint))
            if not metadata_uri:
                return None
            response = await self._http().get(metadata_uri)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                return None
            return normalize_content_url(
                payload.get("image")
                or payload.get("image_url")
                or payload.get("imageUri")
            )
        except Exception:
            # Icons are cosmetic. Missing/bad metadata must never affect the bot.
            return None

    async def resolve(self, mint: str) -> str | None:
        mint = str(mint or "").strip()
        if not mint:
            return None
        now = time.monotonic()
        cached = self._cache.get(mint)
        if cached and cached[0] > now:
            return cached[1]

        lock = self._locks.setdefault(mint, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            cached = self._cache.get(mint)
            if cached and cached[0] > now:
                return cached[1]
            icon = await self._resolve_uncached(mint)
            ttl = self.positive_ttl if icon else self.negative_ttl
            self._cache[mint] = (now + ttl, icon)
            return icon


token_icon_resolver = TokenIconResolver()
