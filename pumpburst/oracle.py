from __future__ import annotations

import asyncio
import time

import httpx

from .config import reveal_secret, settings


class SolUsdOracle:
    def __init__(self) -> None:
        self._price: float | None = None
        self._fetched_mono = 0.0
        self._lock = asyncio.Lock()

    async def price(self) -> float:
        now = time.monotonic()
        if self._price is not None and now - self._fetched_mono < settings.sol_usd_cache_seconds:
            return self._price

        async with self._lock:
            now = time.monotonic()
            if self._price is not None and now - self._fetched_mono < settings.sol_usd_cache_seconds:
                return self._price

            headers: dict[str, str] = {}
            api_key = reveal_secret(settings.pyth_api_key)
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

            url = settings.pyth_hermes_url.rstrip("/") + "/v2/updates/price/latest"
            params = [("ids[]", settings.pyth_sol_usd_feed_id)]
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                payload = response.json()

            parsed = payload.get("parsed") or []
            if not parsed:
                raise RuntimeError("Pyth returned no SOL/USD parsed price")
            price_obj = parsed[0].get("price") or {}
            raw = int(price_obj["price"])
            expo = int(price_obj["expo"])
            value = raw * (10.0**expo)
            if value <= 0:
                raise RuntimeError("Pyth returned invalid SOL/USD price")

            self._price = value
            self._fetched_mono = time.monotonic()
            return value


sol_usd_oracle = SolUsdOracle()
