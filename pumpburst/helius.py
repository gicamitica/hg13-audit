from __future__ import annotations

from dataclasses import dataclass

import httpx

from .config import settings


@dataclass(slots=True, frozen=True)
class TokenIdentity:
    mint: str
    name: str
    symbol: str
    decimals: int
    creator: str | None


class HeliusClient:
    def __init__(self) -> None:
        self._id = 0

    @property
    def configured(self) -> bool:
        return bool(settings.helius_api_key)

    def _url(self) -> str:
        if not settings.helius_api_key:
            raise RuntimeError("PUMPBURST_HELIUS_API_KEY lipsește")
        separator = "&" if "?" in settings.helius_http_url else "?"
        return f"{settings.helius_http_url}{separator}api-key={settings.helius_api_key}"

    async def rpc(self, method: str, params) -> object:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(self._url(), json=payload)
            response.raise_for_status()
            body = response.json()
        if body.get("error"):
            raise RuntimeError(f"Helius {method}: {body['error']}")
        return body.get("result")

    async def token_identity(self, mint: str) -> TokenIdentity:
        result = await self.rpc("getAsset", {"id": mint, "displayOptions": {"showFungible": True}})
        if not isinstance(result, dict):
            raise RuntimeError("Helius getAsset nu a returnat obiect")
        content = result.get("content") or {}
        metadata = content.get("metadata") or {}
        token_info = result.get("token_info") or {}
        name = str(metadata.get("name") or token_info.get("name") or "").strip()
        symbol = str(token_info.get("symbol") or metadata.get("symbol") or "").strip()
        decimals = int(token_info.get("decimals") or 0)

        creator = None
        creators = result.get("creators") or []
        verified = next((item for item in creators if item.get("verified") and item.get("address")), None)
        chosen = verified or next((item for item in creators if item.get("address")), None)
        if chosen:
            creator = str(chosen["address"])
        if not creator:
            authorities = result.get("authorities") or []
            chosen_auth = next((item for item in authorities if item.get("address")), None)
            if chosen_auth:
                creator = str(chosen_auth["address"])
        if not creator:
            creator = await self.creator_for_mint(mint)

        return TokenIdentity(
            mint=mint,
            name=name or symbol or mint[:8],
            symbol=symbol or name or mint[:6],
            decimals=decimals,
            creator=creator,
        )

    @staticmethod
    def _is_creation(row: dict) -> bool:
        meta = row.get("meta") or (row.get("transaction") or {}).get("meta") or {}
        joined = "\n".join(str(item) for item in (meta.get("logMessages") or []))
        pump_create = settings.pump_program_id in joined and (
            "Instruction: CreateV2" in joined or "Instruction: Create" in joined
        )
        meteora_create = settings.meteora_dbc_program_id in joined and (
            "Instruction: InitializeVirtualPool" in joined
            or "Instruction: InitializePool" in joined
        )
        return pump_create or meteora_create

    @staticmethod
    def _first_signer(row: dict) -> str | None:
        message = ((row.get("transaction") or {}).get("message") or {})
        keys = message.get("accountKeys") or []
        for item in keys:
            if isinstance(item, dict) and item.get("signer") and item.get("pubkey"):
                return str(item["pubkey"])
        if keys and isinstance(keys[0], str):
            return str(keys[0])
        return None

    async def creator_for_mint(self, mint: str) -> str | None:
        """Resolve the launcher signer from the mint's oldest creation tx."""
        result = await self.rpc(
            "getTransactionsForAddress",
            [
                mint,
                {
                    "transactionDetails": "full",
                    "sortOrder": "asc",
                    "limit": 20,
                    "encoding": "jsonParsed",
                    "maxSupportedTransactionVersion": 0,
                    "commitment": "confirmed",
                },
            ],
        )
        if not isinstance(result, dict):
            return None
        for row in result.get("data") or []:
            if self._is_creation(row):
                signer = self._first_signer(row)
                if signer:
                    return signer
        return None

    async def count_recent_token_creations(self, wallet: str) -> int:
        """Count creator launch instructions, early-stopping above the threshold."""
        count = 0
        pagination_token: str | None = None
        for _ in range(3):
            config: dict = {
                "transactionDetails": "full",
                "limit": 100,
                "sortOrder": "desc",
                "commitment": "confirmed",
            }
            if pagination_token:
                config["paginationToken"] = pagination_token
            result = await self.rpc("getTransactionsForAddress", [wallet, config])
            if not isinstance(result, dict):
                return count
            rows = result.get("data") or []
            for row in rows:
                if self._is_creation(row):
                    count += 1
                    if count > settings.max_dev_tokens:
                        return count
            pagination_token = result.get("paginationToken")
            if not pagination_token or not rows:
                break
        return count

    async def transaction(self, signature: str) -> dict | None:
        result = await self.rpc(
            "getTransaction",
            [signature, {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 0}],
        )
        return result if isinstance(result, dict) else None


helius_client = HeliusClient()
