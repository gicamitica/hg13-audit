from pumpburst.localization import (
    localize_payload,
    to_english_text,
    translate_dashboard_html,
)


def test_dashboard_translation_is_english_only_for_visible_labels() -> None:
    source = """
    <html lang="ro">
    <div>București</div>
    <div>Migration sniper · Pump.fun + Meteora · PAPER</div>
    <div>MIGRĂRI DETECTATE</div>
    <div>CANDIDAȚI BUY</div>
    <div>RESPINSE</div>
    <div>POZIȚII DESCHISE PAPER</div>
    <div>ExitGuard PROFIT / LOSS STALL</div>
    <div>ISTORIC TRADING</div>
    <div>Rată de succes</div>
    <div>Nicio poziție PAPER deschisă.</div>
    <div>Niciun trade PAPER închis încă.</div>
    <script>new Date().toLocaleTimeString('ro-RO')</script>
    """

    translated = translate_dashboard_html(source)

    assert '<html lang="en">' in translated
    assert "Bucharest" in translated
    assert "First executable scalp · post-launch tx · fixed 5s · PAPER" in translated
    assert "NEW PUMP LAUNCHES" in translated
    assert "FIRST EXECUTABLE BUYS" in translated
    assert "TECHNICAL SKIPS" in translated
    assert "OPEN 5s SCALPS" in translated
    assert "FIXED SCALP · SELL @ 5.0s" in translated
    assert "5s SCALP HISTORY" in translated
    assert "Win Rate" in translated
    assert "No open PAPER scalps." in translated
    assert "No closed PAPER scalps yet." in translated
    assert "toLocaleTimeString('en-GB')" in translated

    for stale_label in (
        "București",
        "Migration sniper · Pump.fun + Meteora · PAPER",
        "MIGRĂRI DETECTATE",
        "CANDIDAȚI BUY",
        "RESPINSE",
        "POZIȚII DESCHISE PAPER",
        "ExitGuard PROFIT / LOSS STALL",
        "ISTORIC TRADING",
        "Rată de succes",
        "Nicio poziție PAPER deschisă.",
        "Niciun trade PAPER închis încă.",
    ):
        assert stale_label not in translated


def test_dashboard_translation_uses_usd_trade_size_for_first_price_runtime() -> None:
    source = """
    renderGuard(d.exit_guard_enabled);
    document.getElementById('size').textContent=`${Number(d.buy_amount_sol||0).toFixed(3)} SOL`;
    """

    translated = translate_dashboard_html(source)

    assert "renderGuard(d.strategy==='LEGACY_BURST'?true:d.exit_guard_enabled);" in translated
    assert "document.getElementById('size').textContent=money(d.trade_size_usd);" in translated
    assert "buy_amount_sol" not in translated


def test_dashboard_translation_hardens_refresh_rendering() -> None:
    source = """
    document.getElementById('sideEquity').textContent=money(f.equity_usd);
    }catch(e){document.getElementById('clock').textContent='API offline'}
    """

    translated = translate_dashboard_html(source)

    assert "const sideEquityEl=document.getElementById('sideEquity')" in translated
    assert "if(sideEquityEl)sideEquityEl.textContent=money(f.equity_usd)" in translated
    assert "console.error('PumpBurst refresh failed',e)" in translated
    assert "Dashboard error" in translated
    assert "API offline" not in translated


def test_runtime_message_translation_preserves_numbers() -> None:
    assert to_english_text("creator/dev indisponibil") == "creator/dev unavailable"
    assert (
        to_english_text("dev a lansat 6 tokenuri > max 5")
        == "developer launched 6 tokens > max 5"
    )
    assert (
        to_english_text("PAPER BUY eșuat: RuntimeError: HOLDER GUARD: token account indisponibil")
        == "PAPER BUY failed: RuntimeError: HOLDER GUARD: token account unavailable"
    )
    assert to_english_text("name prea scurt (<2)") == "name too short (<2)"
    assert (
        to_english_text("migrare stale 71.4s > 60s")
        == "stale migration 71.4s > 60s"
    )


def test_payload_localization_does_not_rewrite_token_identity() -> None:
    payload = {
        "symbol": "Poziții",
        "name": "București",
        "mint": "FnXa8yo4UZL7gZvCD15PfekxymSxKRJPNikRwHTgpump",
        "reason": "creator/dev indisponibil",
        "metadata": {
            "exit_guard_status": "ARMED",
            "mark_error": "token account indisponibil",
        },
    }

    translated = localize_payload(payload)

    assert translated["symbol"] == "Poziții"
    assert translated["name"] == "București"
    assert translated["mint"] == payload["mint"]
    assert translated["reason"] == "creator/dev unavailable"
    assert translated["metadata"]["exit_guard_status"] == "ARMED"
    assert translated["metadata"]["mark_error"] == "token account unavailable"
