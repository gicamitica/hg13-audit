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

    def cache_age_seconds(self) -> float | None:
        if self._price is None or self._fetched_mono <= 0:
            return None
        return max(0.0, time.monotonic() - self._fetched_mono)

    def cached_price(self, *, max_age_seconds: float | None = None) -> float | None:
        """Return a recent in-memory price without performing network I/O."""
        if self._price is None:
            return None
        max_age = settings.sol_usd_cache_seconds if max_age_seconds is None else max_age_seconds
        age = self.cache_age_seconds()
        if age is None or age > max_age:
            return None
        return self._price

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
