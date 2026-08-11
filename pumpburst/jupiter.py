from __future__ import annotations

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
    @property
    def configured(self) -> bool:
        return bool(reveal_secret(settings.jupiter_api_key))

    async def quote_exact_in(
        self,
        *,
        input_mint: str,
        output_mint: str,
        amount_raw: int,
        slippage_pct: float | None = None,
    ) -> JupiterQuote:
        api_key = reveal_secret(settings.jupiter_api_key)
        if not api_key:
            raise RuntimeError("PUMPBURST_JUPITER_API_KEY lipsește")
        slippage_pct = settings.slippage_pct if slippage_pct is None else slippage_pct
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(int(amount_raw)),
            "slippageBps": str(int(round(slippage_pct * 100))),
            "swapMode": "ExactIn",
            "restrictIntermediateTokens": "true",
        }
        headers = {"x-api-key": api_key}
        url = settings.jupiter_api_url.rstrip("/") + "/swap/v1/quote"
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, params=params, headers=headers)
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
