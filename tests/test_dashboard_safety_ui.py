from pumpburst.dashboard import DASHBOARD_HTML


def test_finance_card_is_simplified_and_details_are_conditional():
    assert "Situație PAPER" in DASHBOARD_HTML
    assert "Equity actuală" in DASHBOARD_HTML
    assert 'id="openCount"' in DASHBOARD_HTML
    assert 'id="financeDetail"' in DASHBOARD_HTML
    assert "if(openCount>0)" in DASHBOARD_HTML
    assert "Fără poziții deschise" in DASHBOARD_HTML


def test_open_positions_show_exit_guard_state_and_both_stalls():
    assert "PROFIT STALL 30s / LOSS STALL 30s" in DASHBOARD_HTML
    assert "<th>EXIT GUARD</th>" in DASHBOARD_HTML
    assert "m.exit_guard_status||'ARMED'" in DASHBOARD_HTML
