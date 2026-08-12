from pumpburst.dashboard import DASHBOARD_HTML


def test_dashboard_uses_compact_trading_layout():
    assert 'class="app"' in DASHBOARD_HTML
    assert 'class="sidebar"' in DASHBOARD_HTML
    assert "MIGRĂRI DETECTATE" in DASHBOARD_HTML
    assert "CANDIDAȚI BUY" in DASHBOARD_HTML
    assert "RESPINSE" in DASHBOARD_HTML
    assert "POZIȚII DESCHISE PAPER" in DASHBOARD_HTML
    assert "ISTORIC TRADING" in DASHBOARD_HTML
    assert 'id="eventsSession"' in DASHBOARD_HTML
    assert 'id="openCount"' in DASHBOARD_HTML


def test_dashboard_keeps_exit_guard_and_manual_sell_controls():
    assert "ExitGuard PROFIT / LOSS STALL" in DASHBOARD_HTML
    assert "exit_guard_status||'ARMED'" in DASHBOARD_HTML
    assert "sellPosition" in DASHBOARD_HTML
    assert "SELL PAPER 100%" in DASHBOARD_HTML


def test_dashboard_supports_token_icons_with_safe_fallback():
    assert "icon_url" in DASHBOARD_HTML
    assert "image_url" in DASHBOARD_HTML
    assert "tokenicon" in DASHBOARD_HTML
    assert "onerror=\"this.remove()\"" in DASHBOARD_HTML
    assert "symbol||r?.name||'?'" in DASHBOARD_HTML


def test_dashboard_limits_home_tables_to_five_rows():
    assert ".slice(0,5)" in DASHBOARD_HTML
