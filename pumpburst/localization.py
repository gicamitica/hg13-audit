from __future__ import annotations

import re
from typing import Any


_DASHBOARD_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ('<html lang="ro">', '<html lang="en">'),
    ("toLocaleTimeString('ro-RO'", "toLocaleTimeString('en-GB'"),
    ("București", "Bucharest"),
    ("Migration sniper · Pump.fun + Meteora · PAPER", "Launch sniper · Pump.fun · PAPER"),
    ("MIGRĂRI DETECTATE", "LIVE LAUNCHES"),
    ("CANDIDAȚI BUY", "BUY CANDIDATES"),
    ("RESPINSE", "REJECTED"),
    ("POZIȚII DESCHISE PAPER", "OPEN PAPER POSITIONS"),
    ("ISTORIC TRADING", "TRADING HISTORY"),
    ("Migrări detectate", "Launch events"),
    ("Migrări", "Launches"),
    ("Candidați", "Candidates"),
    ("Poziții deschise", "Open Positions"),
    ("Poziții", "Positions"),
    ("Istoric", "History"),
    ("P&L total", "Total P&L"),
    ("realizat", "realized"),
    ("Rată de succes", "Win Rate"),
    ("valoare", "value"),
    ("Evenimente sesiune", "Session Events"),
    ("ExitGuard PROFIT / LOSS STALL", "SNIPER EXIT · 6% STOP / 3% TRAIL / 20s MAX"),
    ("ExitGuard", "Sniper Exit"),
    ("Sistem OK", "PAPER ENGINE"),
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
    ("Nicio poziție PAPER deschisă.", "No open PAPER positions."),
    ("Niciun trade PAPER închis încă.", "No closed PAPER trades yet."),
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
        return [localize_payload(item, key=key) for item in value]
    if isinstance(value, str) and key in _LOCALIZED_KEYS:
        return to_english_text(value)
    return value
