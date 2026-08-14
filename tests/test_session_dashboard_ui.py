from pumpburst.localization import translate_dashboard_html


def test_dashboard_labels_are_session_first() -> None:
    source = """
    <div>Equity PAPER</div>
    <div>P&L total</div>
    <div>Win / Loss</div>
    <div>Rată de succes</div>
    <div>Evenimente sesiune</div>
    """

    translated = translate_dashboard_html(source)

    assert "Ledger Equity" in translated
    assert "Session P&L" in translated
    assert "Session Win / Loss" in translated
    assert "Session Win Rate" in translated
    assert "Session Launches" in translated


def test_dashboard_javascript_reads_session_metrics() -> None:
    source = """
    tp.textContent=money(f.total_pnl_usd);
    tp.className=`v ${pnlCls(f.total_pnl_usd)}`;
    document.getElementById('realizedMini').textContent=`realizat ${money(f.realized_pnl_usd)}`;
    document.getElementById('wl').textContent=`${f.wins||0} / ${f.losses||0}`;
    document.getElementById('tradesTotal').textContent=`${f.closed_trades_count||0} total`;
    const wr=document.getElementById('winRate');wr.textContent=f.win_rate_pct==null?'—':`${Number(f.win_rate_pct).toFixed(1)}%`;wr.className=`v ${Number(f.win_rate_pct||0)>=50?'pos':''}`;
    document.getElementById('eventsSession').textContent=String(feed.events_since_start??feed.events??0);
    """

    translated = translate_dashboard_html(source)

    assert "money(f.session_total_pnl_usd??0)" in translated
    assert "f.session_wins||0" in translated
    assert "f.session_losses||0" in translated
    assert "f.session_closed_trades_count||0" in translated
    assert "f.session_win_rate_pct" in translated
    assert "feed.session_launches??0" in translated
    assert "lifetime_realized_pnl_usd" in translated
