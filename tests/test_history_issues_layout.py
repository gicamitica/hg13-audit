from pumpburst.dashboard import DASHBOARD_HTML
from pumpburst.localization import translate_dashboard_html


def test_history_merges_execution_issues_and_expands_results() -> None:
    html = translate_dashboard_html(DASHBOARD_HTML)

    assert "5s SCALP HISTORY + ISSUES" in html
    assert '<span>TECHNICAL SKIPS</span>' not in html
    assert 'id="rejectedWrap"' not in html
    assert "function historyTable(trades,issues,tz)" in html
    assert "merged.slice(0,18)" in html
    assert ">ISSUE</span>" in html
    assert ">SCALP</span>" in html
    assert "historyRows=historyTable(d.closed_trades||[],rejected,d.timezone)" in html
    assert "historyRows.shown" in html
    assert "historyRows.total" in html


def test_dashboard_uses_two_primary_cards_and_equal_bottom_columns() -> None:
    html = translate_dashboard_html(DASHBOARD_HTML)

    assert "grid-template-columns:repeat(2,minmax(0,1fr))" in html
    assert "grid-template-columns:minmax(360px,.95fr) minmax(0,1.45fr)" not in html
    assert "#tradesWrap{max-height:520px}" in html
