from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import httpx

from .config import reveal_secret, settings


@dataclass(slots=True, frozen=True)
class JupiterQuote:
    input_mint: str
    output_mint: str
    in_amount: int
    out_amount: int
    other_amount_threshold: int
    price_impact_pct: float
    raw: dict


class JupiterClient:
    """Jupiter quote client.

    Jupiter supports keyless requests at a reduced rate.  When no API key is
    configured we therefore keep the client available for PAPER and serialize
    requests with a conservative 2.1s minimum interval (below the documented
    0.5 RPS keyless limit).  If a key is configured later, the header is added
    and the keyless throttle is disabled.
    """

    def __init__(self) -> None:
        self._keyless_lock = asyncio.Lock()
        self._last_keyless_request_mono = 0.0

    @property
    def configured(self) -> bool:
        return bool(settings.jupiter_api_url)

    async def _keyless_throttle(self) -> None:
        async with self._keyless_lock:
            now = time.monotonic()
            wait_for = 2.1 - (now - self._last_keyless_request_mono)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_keyless_request_mono = time.monotonic()

    async def quote_exact_in(
        self,
        *,
        input_mint: str,
        output_mint: str,
        amount_raw: int,
        slippage_pct: float | None = None,
    ) -> JupiterQuote:
        api_key = reveal_secret(settings.jupiter_api_key)
        slippage_pct = settings.slippage_pct if slippage_pct is None else slippage_pct
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(int(amount_raw)),
            "slippageBps": str(int(round(slippage_pct * 100))),
            "swapMode": "ExactIn",
            "restrictIntermediateTokens": "true",
        }
        headers = {"x-api-key": api_key} if api_key else {}
        if not api_key:
            await self._keyless_throttle()

        url = settings.jupiter_api_url.rstrip("/") + "/swap/v1/quote"
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, params=params, headers=headers)
            if response.status_code == 429:
                raise RuntimeError("Jupiter keyless rate limit (HTTP 429)")
            response.raise_for_status()
            body = response.json()
        if body.get("error"):
            raise RuntimeError(f"Jupiter quote: {body['error']}")
        out_amount = int(body.get("outAmount") or 0)
        if out_amount <= 0:
            raise RuntimeError("Jupiter quote fără outAmount")
        return JupiterQuote(
            input_mint=input_mint,
            output_mint=output_mint,
            in_amount=int(body.get("inAmount") or amount_raw),
            out_amount=out_amount,
            other_amount_threshold=int(body.get("otherAmountThreshold") or 0),
            price_impact_pct=float(body.get("priceImpactPct") or 0.0),
            raw=body,
        )


jupiter_client = JupiterClient()
