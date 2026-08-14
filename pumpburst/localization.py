from __future__ import annotations

import re
from typing import Any


_HISTORY_TABLE_JS = r"""function historyTable(trades,issues,tz){const merged=[...(trades||[]).map(r=>({...r,_kind:'trade',_ts:r.closed_utc||r.opened_utc})),...(issues||[]).map(r=>({...r,_kind:'issue',_ts:r.launch_utc}))].filter(r=>r._ts).sort((a,b)=>new Date(b._ts)-new Date(a._ts));const list=merged.slice(0,18);if(!list.length)return {html:'<div class=\"empty\">No scalp results or execution issues yet.</div>',shown:0,total:0};const body=list.map(r=>{if(r._kind==='issue')return `<tr class=\"history-issue\"><td><span class=\"badgestatus reject\">ISSUE</span></td><td>${tokenCell(r)}</td><td>—</td><td>—</td><td>—</td><td class=\"reason reject\" title=\"${esc(r.reason||'')}\">${esc(shortReason(r.reason))}</td><td>${localTime(r.launch_utc,tz)}</td></tr>`;return `<tr><td><span class=\"badgestatus select\">SCALP</span></td><td>${tokenCell(r)}</td><td class=\"pnl ${pnlCls(r.pnl_usd)}\">${money(r.pnl_usd)}</td><td class=\"pnl ${pnlCls(r.return_pct)}\">${num(r.return_pct,1)}%</td><td>${compactHold(r.hold_ms)}</td><td class=\"reason\" title=\"${esc(r.exit_reason||'')}\">${esc(shortReason(r.exit_reason))}</td><td>${localTime(r.closed_utc,tz)}</td></tr>`}).join('');return {html:`<table><thead><tr><th>Type</th><th>Meme</th><th>P&L</th><th>Return</th><th>Hold</th><th>Reason</th><th>Time</th></tr></thead><tbody>${body}</tbody></table>`,shown:list.length,total:merged.length}}
function renderTrading"""


_DASHBOARD_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ('<html lang="ro">', '<html lang="en">'),
    ("toLocaleTimeString('ro-RO'", "toLocaleTimeString('en-GB'"),
    ("București", "Bucharest"),
    ("Migration sniper · Pump.fun + Meteora · PAPER", "First executable scalp · post-launch tx · fixed 5s · PAPER"),
    (
        ".topgrid{display:grid;grid-template-columns:1.04fr 1.04fr 1fr;gap:10px;min-width:0}",
        ".topgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;min-width:0}",
    ),
    (
        ".bottomgrid{display:grid;grid-template-columns:1.18fr 1fr;gap:10px;min-width:0}",
        ".bottomgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;min-width:0}",
    ),
    (
        ".scroll{overflow:auto;max-width:100%}",
        ".scroll{overflow:auto;max-width:100%}#tradesWrap{max-height:520px}.history-issue td{background:rgba(255,100,110,.035)}",
    ),
    (
        '<div class="card"><div class="title"><span>RESPINSE</span><span class="count" id="rejectedCount">0</span></div><div class="scroll" id="rejectedWrap"></div></div>',
        "",
    ),
    (
        '<div class="card"><div class="title"><span>ISTORIC TRADING</span><span class="count">recent</span></div>',
        '<div class="card"><div class="title"><span>ISTORIC TRADING</span><span class="count" id="historyCount">recent</span></div>',
    ),
    # Replace metric bindings before generic word translations can alter the
    # source snippets. The dashboard is session-first; lifetime ledger totals
    # remain available through explicit API aliases and the equity card.
    (
        "tp.textContent=money(f.total_pnl_usd);",
        "tp.textContent=money(f.session_total_pnl_usd??0);",
    ),
    (
        "tp.className=`v ${pnlCls(f.total_pnl_usd)}`;",
        "tp.className=`v ${pnlCls(f.session_total_pnl_usd??0)}`;",
    ),
    (
        "document.getElementById('realizedMini').textContent=`realizat ${money(f.realized_pnl_usd)}`;",
        "document.getElementById('realizedMini').textContent=`session realized ${money(f.session_realized_pnl_usd??0)} · lifetime ${money(f.lifetime_realized_pnl_usd??f.realized_pnl_usd)}`;",
    ),
    (
        "document.getElementById('wl').textContent=`${f.wins||0} / ${f.losses||0}`;",
        "document.getElementById('wl').textContent=`${f.session_wins||0} / ${f.session_losses||0}`;",
    ),
    (
        "document.getElementById('tradesTotal').textContent=`${f.closed_trades_count||0} total`;",
        "document.getElementById('tradesTotal').textContent=`${f.session_closed_trades_count||0} session trades`;",
    ),
    ("f.win_rate_pct", "f.session_win_rate_pct"),
    (
        "document.getElementById('eventsSession').textContent=String(feed.events_since_start??feed.events??0);",
        "document.getElementById('eventsSession').textContent=String(feed.session_launches??0);",
    ),
    (
        "document.getElementById('rejectedCount').textContent=String(rejected.length);",
        "",
    ),
    (
        "document.getElementById('rejectedWrap').innerHTML=migrationTable(rejected,'rejected');",
        "",
    ),
    (
        "document.getElementById('tradesWrap').innerHTML=tradeTable(d.closed_trades||[],d.timezone);",
        "const historyRows=historyTable(d.closed_trades||[],rejected,d.timezone);document.getElementById('tradesWrap').innerHTML=historyRows.html;const historyCountEl=document.getElementById('historyCount');if(historyCountEl)historyCountEl.textContent=`${historyRows.shown} shown · ${historyRows.total} recent`;",
    ),
    ("MIGRĂRI DETECTATE", "NEW PUMP LAUNCHES"),
    ("CANDIDAȚI BUY", "FIRST EXECUTABLE BUYS"),
    ("RESPINSE", "TECHNICAL SKIPS"),
    ("POZIȚII DESCHISE PAPER", "OPEN 5s SCALPS"),
    ("ISTORIC TRADING", "5s SCALP HISTORY + ISSUES"),
    ("Migrări detectate", "Actual launches"),
    ("Migrări", "Launches"),
    ("Candidați", "Auto Buys"),
    ("Poziții deschise", "Open Scalps"),
    ("Poziții", "Scalps"),
    ("Istoric", "History"),
    ("Equity PAPER", "Ledger Equity"),
    ("P&L total", "Session P&L"),
    ("Win / Loss", "Session Win / Loss"),
    ("realizat", "realized"),
    ("Rată de succes", "Session Win Rate"),
    ("valoare", "value"),
    ("Evenimente sesiune", "Session Launches"),
    ("ExitGuard PROFIT / LOSS STALL", "FIXED SCALP · SELL @ 5.0s"),
    ("ExitGuard", "Fixed 5s"),
    ("Sistem OK", "POST-LAUNCH PAPER ENGINE"),
    ("Ultima migrare", "Last launch"),
    ("Sesiune", "Session"),
    ("Încă nu sunt date.", "No data yet."),
    ("Sursă", "Source"),
    ("Vârstă", "Age"),
    ("De ce", "Reason"),
    ("Motiv", "Reason"),
    ("Intrare", "Entry"),
    ("Timp", "Time"),
    ("Ieșire", "Exit"),
    ("Nicio poziție PAPER deschisă.", "No open PAPER scalps."),
    ("Niciun trade PAPER închis încă.", "No closed PAPER scalps yet."),
    (
        "SELL PAPER 100% din această poziție?",
        "SELL 100% of this PAPER position?",
    ),
    (
        "document.getElementById('size').textContent=`${Number(d.buy_amount_sol||0).toFixed(3)} SOL`;",
        "document.getElementById('size').textContent=money(d.trade_size_usd);",
    ),
    (
        "renderGuard(d.exit_guard_enabled);",
        "renderGuard(d.strategy==='LEGACY_BURST'?true:d.exit_guard_enabled);",
    ),
    (
        "document.getElementById('sideEquity').textContent=money(f.equity_usd);",
        "const sideEquityEl=document.getElementById('sideEquity');if(sideEquityEl)sideEquityEl.textContent=money(f.equity_usd);",
    ),
    (
        "}catch(e){document.getElementById('clock').textContent='API offline'}",
        "}catch(e){console.error('PumpBurst refresh failed',e);const clockEl=document.getElementById('clock');if(clockEl)clockEl.textContent='Dashboard error'}",
    ),
)

_TEXT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("LIVE execution rămâne dezactivat", "LIVE execution remains disabled"),
    ("manual transcript SELL indisponibil în legacy mode", "manual transcript SELL unavailable in legacy mode"),
    ("identity/metadata RPC indisponibilă", "identity/metadata RPC unavailable"),
    ("token name/symbol metadata indisponibilă", "token name/symbol metadata unavailable"),
    ("creator/dev indisponibil", "creator/dev unavailable"),
    ("dev history indisponibil", "developer history unavailable"),
    ("PAPER BUY eșuat", "PAPER BUY failed"),
    ("PAPER BUY imposibil", "PAPER BUY unavailable"),
    ("Jupiter indisponibil", "Jupiter unavailable"),
    ("HOLDER GUARD: token account indisponibil", "HOLDER GUARD: token account unavailable"),
    ("token account indisponibil", "token account unavailable"),
    ("token decimals indisponibile pentru BUY", "token decimals unavailable for BUY"),
    ("mint account indisponibil după retry", "mint account unavailable after retry"),
    ("mint account indisponibil", "mint account unavailable"),
    ("mint account nu poate fi verificat jsonParsed", "mint account cannot be verified via jsonParsed"),
    ("mint/freeze authority indisponibilă", "mint/freeze authority unavailable"),
    ("mint authority activă", "mint authority active"),
    ("freeze authority activă", "freeze authority active"),
    ("RUG GUARD: fără quote SELL 100%", "RUG GUARD: no 100% SELL quote"),
    ("fără quote BUY după migrare", "no BUY quote after migration"),
    ("migrare detectată; rulez filtrele", "migration detected; running filters"),
    ("limită poziții deschise (atomic)", "open position limit reached (atomic)"),
    ("limită poziții deschise", "open position limit reached"),
    ("STOP activ înainte de BUY", "STOP active before BUY"),
    ("migrare anterioară ultimului START; BUY anulat", "migration predates latest START; BUY cancelled"),
    ("migrare stale după coada de BUY", "migration stale after BUY queue"),
    ("duplicate name în sesiunea START", "duplicate name in START session"),
    ("STOP/control schimbat în timpul pre-buy; BUY anulat", "STOP/control changed during pre-buy; BUY cancelled"),
    ("cash PAPER insuficient", "insufficient PAPER cash"),
    ("PUMPPORTAL_API_KEY lipsește", "PUMPPORTAL_API_KEY missing"),
    ("SOLANA RPC/WS indisponibil", "SOLANA RPC/WS unavailable"),
    ("lipsesc:", "missing:"),
    ("nume non-ASCII", "non-ASCII name"),
)

_TEXT_REGEX_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"name prea scurt \(<(?P<n>\d+)\)"), r"name too short (<\g<n>)"),
    (
        re.compile(r"migrare stale (?P<age>[0-9.]+)s > (?P<limit>[0-9.]+)s"),
        r"stale migration \g<age>s > \g<limit>s",
    ),
    (
        re.compile(r"dev a lansat (?P<count>\d+) tokenuri > max (?P<max>\d+)"),
        r"developer launched \g<count> tokens > max \g<max>",
    ),
    (
        re.compile(r"cooldown: mai sunt (?P<seconds>[0-9.]+)s"),
        r"cooldown: \g<seconds>s remaining",
    ),
    (
        re.compile(r"cooldown atomic: mai sunt (?P<seconds>[0-9.]+)s"),
        r"atomic cooldown: \g<seconds>s remaining",
    ),
)

_LOCALIZED_KEYS = {
    "reason",
    "exit_reason",
    "feed_error",
    "error",
    "detail",
    "exit_guard_status",
    "mark_error",
    "last_quote_error",
}


def translate_dashboard_html(html: str) -> str:
    """Return the PumpBurst dashboard with an English-only visible interface."""
    translated = html
    for source, target in _DASHBOARD_REPLACEMENTS:
        translated = translated.replace(source, target)
    translated = re.sub(
        r"function tradeTable\(rows,tz\)\{.*?\}\nfunction renderTrading",
        lambda _: _HISTORY_TABLE_JS,
        translated,
        count=1,
        flags=re.S,
    )
    return translated


def to_english_text(value: str | None) -> str | None:
    """Translate known user-visible runtime messages without changing semantics."""
    if value is None:
        return None
    translated = str(value)
    for source, target in _TEXT_REPLACEMENTS:
        translated = translated.replace(source, target)
    for pattern, replacement in _TEXT_REGEX_REPLACEMENTS:
        translated = pattern.sub(replacement, translated)
    return translated


def localize_payload(value: Any, *, key: str | None = None) -> Any:
    """Translate only user-visible message fields in API payloads.

    Token names, symbols, mint addresses, signatures and trading numbers are never
    rewritten. This keeps localization strictly presentation-only.
    """
    if isinstance(value, dict):
        return {item_key: localize_payload(item, key=item_key) for item_key, item in value.items()}
    if isinstance(value, list):
        return [localize_payload(item, key=key) for item_key, item in value.items()]
    if isinstance(value, str) and key in _LOCALIZED_KEYS:
        return to_english_text(value)
    return value