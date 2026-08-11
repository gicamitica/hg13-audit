from pumpburst.curve import buy_price_impact_bps, sell_price_impact_bps, spot_price_sol


def test_curve_price_and_impact_are_directionally_correct():
    virtual_sol = 30_000_000_000
    virtual_token = 1_073_000_000_000_000

    spot = spot_price_sol(virtual_sol, virtual_token)
    small_buy = buy_price_impact_bps(
        virtual_sol_reserves=virtual_sol,
        virtual_token_reserves=virtual_token,
        sol_input=0.05,
    )
    big_buy = buy_price_impact_bps(
        virtual_sol_reserves=virtual_sol,
        virtual_token_reserves=virtual_token,
        sol_input=1.0,
    )
    sell = sell_price_impact_bps(
        virtual_sol_reserves=virtual_sol,
        virtual_token_reserves=virtual_token,
        token_input=1_000_000.0,
    )

    assert spot > 0
    assert small_buy > 0
    assert big_buy > small_buy
    assert sell > 0
