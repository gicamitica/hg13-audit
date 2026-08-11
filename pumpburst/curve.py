from __future__ import annotations

LAMPORTS_PER_SOL = 1_000_000_000
TOKEN_DECIMALS_FACTOR = 1_000_000


def spot_price_sol(virtual_sol_reserves: int, virtual_token_reserves: int) -> float:
    if virtual_sol_reserves <= 0 or virtual_token_reserves <= 0:
        raise ValueError("virtual reserves must be positive")
    # raw SOL/token reserve ratio adjusted for 9 SOL vs 6 Pump-token decimals
    return (virtual_sol_reserves / virtual_token_reserves) * 1e-3


def buy_price_impact_bps(
    *, virtual_sol_reserves: int, virtual_token_reserves: int, sol_input: float
) -> float:
    if sol_input <= 0:
        return 0.0
    spot = spot_price_sol(virtual_sol_reserves, virtual_token_reserves)
    sol_in_raw = sol_input * LAMPORTS_PER_SOL
    k = virtual_sol_reserves * virtual_token_reserves
    new_sol = virtual_sol_reserves + sol_in_raw
    new_token = k / new_sol
    token_out_raw = virtual_token_reserves - new_token
    token_out = token_out_raw / TOKEN_DECIMALS_FACTOR
    if token_out <= 0:
        raise ValueError("curve produced no token output")
    effective = sol_input / token_out
    return max(0.0, ((effective / spot) - 1) * 10_000)


def sell_price_impact_bps(
    *, virtual_sol_reserves: int, virtual_token_reserves: int, token_input: float
) -> float:
    if token_input <= 0:
        return 0.0
    spot = spot_price_sol(virtual_sol_reserves, virtual_token_reserves)
    token_in_raw = token_input * TOKEN_DECIMALS_FACTOR
    k = virtual_sol_reserves * virtual_token_reserves
    new_token = virtual_token_reserves + token_in_raw
    new_sol = k / new_token
    sol_out_raw = virtual_sol_reserves - new_sol
    sol_out = sol_out_raw / LAMPORTS_PER_SOL
    if sol_out <= 0:
        raise ValueError("curve produced no SOL output")
    effective = sol_out / token_input
    return max(0.0, (1 - (effective / spot)) * 10_000)
