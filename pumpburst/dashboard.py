DASHBOARD_HTML = r'''<!doctype html>
<html lang="ro">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>PumpBurst</title>
<style>
:root{color-scheme:dark;--bg:#0a0c10;--card:#11151b;--line:#222832;--text:#eef2f7;--muted:#8d98a8;--green:#27d17f;--red:#ff5c6c;--yellow:#f4c95d;--blue:#7ab8ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.wrap{max-width:1500px;margin:0 auto;padding:24px}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;gap:18px}.brand{font-size:24px;font-weight:800}.sub{color:var(--muted);margin-top:3px}.chips{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;align-items:center}.chip{border:1px solid var(--line);background:var(--card);padding:8px 11px;border-radius:10px}.mode{color:var(--yellow);font-weight:800}.feed.connected{color:var(--green);font-weight:800}.feed.partial,.feed.starting,.feed.idle{color:var(--yellow);font-weight:800}.feed.disconnected,.feed.stopped,.feed.blocked{color:var(--red);font-weight:800}.trading.running,.guard.on{color:var(--green);font-weight:800}.trading.paused,.guard.off{color:var(--red);font-weight:800}.ctlbtn,.sellbtn{border:1px solid var(--line);border-radius:10px;padding:9px 15px;font-weight:900;cursor:pointer}.ctlbtn{background:#173b28;color:#8ff0bb}.ctlbtn.stop,.sellbtn{background:#451b22;color:#ff9ca6}.ctlbtn:disabled,.sellbtn:disabled{opacity:.5;cursor:wait}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-bottom:18px}.title{padding:14px 16px;border-bottom:1px solid var(--line);font-weight:800;font-size:16px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.finance{display:grid;grid-template-columns:repeat(6,1fr);gap:0}.finance.detail{display:none;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--line);background:#0e1217}.metric{padding:16px;border-right:1px solid var(--line)}.finance .metric:last-child{border-right:0}.metric .k{color:var(--muted);font-size:12px;margin-bottom:6px}.metric .v{font-size:20px;font-weight:800}.finance-note{padding:11px 16px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}.notice{padding:10px 14px;border-bottom:1px solid var(--line);color:var(--yellow);display:none}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:11px 14px;border-bottom:1px solid #1b2028;white-space:nowrap}th{color:var(--muted);font-size:12px;font-weight:650}tr:last-child td{border-bottom:0}.sym{font-weight:800}.source{color:var(--blue);font-weight:800}.mint{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);font-size:12px}.muted{color:var(--muted)}.watch{color:var(--yellow)}.select{color:var(--green);font-weight:800}.reject{color:var(--red);font-weight:800}.reason{white-space:normal;min-width:300px}.guardstate{white-space:normal;min-width:180px}.empty{padding:28px;text-align:center;color:var(--muted)}.pnl.pos{color:var(--green)}.pnl.neg{color:var(--red)}.scroll{overflow:auto}
@media(max-width:1100px){.finance{grid-template-columns:repeat(3,1fr)}.finance.detail{grid-template-columns:repeat(2,1fr)}.metric{border-bottom:1px solid var(--line)}}
@media(max-width:900px){.grid{grid-template-columns:1fr}.top{align-items:flex-start;flex-direction:column}.chips{justify-content:flex-start}.finance,.finance.detail{grid-template-columns:1fr 1fr}}
</style>
</head>
<body><main class="wrap">
<div class="top">
  <div><div class="brand">PumpBurst</div><div class="sub">Migration sniper · Pump.fun + Meteora · PAPER</div></div>
  <div class="chips">
    <div class="chip mode" id="mode">PAPER</div>
    <div class="chip" id="launchpad">BOTH</div>
    <div class="chip trading paused" id="tradingChip">AUTO BUY: <b id="tradingStatus">OFF</b></div>
    <div class="chip guard off" id="guardChip">EXIT GUARD: <b id="guardStatus">OFF</b></div>
    <button class="ctlbtn" id="controlBtn" type="button" onclick="toggleTrading()">START</button>
    <div class="chip feed idle" id="feedChip">FEED: <b id="feed">IDLE</b></div>
    <div class="chip">Ora București: <b id="clock">—</b></div>
    <div class="chip">BUY: <b id="size">—</b></div>
    <div class="chip">P&L TOTAL: <b id="pnl">$0.00</b></div>
  </div>
</div>

<section class="card"><div class="notice" id="feedError"></div>
  <div class="title">Situație PAPER</div>
  <div class="finance">
    <div class="metric"><div class="k">Sold inițial</div><div class="v" id="startBalance">—</div></div>
    <div class="metric"><div class="k">Equity actuală</div><div class="v" id="equity">—</div></div>
    <div class="metric"><div class="k">P&L total</div><div class="v pnl" id="totalPnl">$0.00</div></div>
    <div class="metric"><div class="k">Poziții deschise</div><div class="v" id="openCount">0</div></div>
    <div class="metric"><div class="k">Trade-uri W / L</div><div class="v" id="wl">0 / 0</div></div>
    <div class="metric"><div class="k">Win rate</div><div class="v" id="winRate">—</div></div>
  </div>
  <div class="finance detail" id="financeDetail">
    <div class="metric"><div class="k">Cash disponibil</div><div class="v" id="cashBalance">—</div></div>
    <div class="metric"><div class="k">Valoare poziții</div><div class="v" id="openCapital">$0.00</div></div>
    <div class="metric"><div class="k">P&L nerealizat</div><div class="v pnl" id="unrealizedPnl">$0.00</div></div>
    <div class="metric"><div class="k">P&L realizat</div><div class="v pnl" id="realizedPnl">$0.00</div></div>
  </div>
  <div class="finance-note" id="financeNote">Fără poziții deschise · Equity = cash · P&L total = P&L realizat.</div>
</section>

<section class="card"><div class="title">Migrări / graduări detectate</div><div class="scroll" id="newWrap"></div></section>
<div class="grid">
  <section class="card"><div class="title">Trec filtrele — candidate BUY</div><div class="scroll" id="selectedWrap"></div></section>
  <section class="card"><div class="title">Respinse — și de ce</div><div class="scroll" id="rejectedWrap"></div></section>
</div>
<section class="card"><div class="title">Poziții deschise PAPER · ExitGuard: PROFIT STALL 30s / LOSS STALL 30s · SELL manual 100%</div><div class="scroll" id="openWrap"></div></section>
<section class="card"><div class="title">Istoric trade-uri PAPER — data și ora București</div><div class="scroll" id="tradesWrap"></div></section>
</main>
<script>
let tradingEnabled=false;
const money=n=>n===null||n===undefined?'—':`$${Number(n).toFixed(2)}`;
const num=(n,d=1)=>Number(n||0).toFixed(d);
const mintShort=m=>{const s=String(m||'');return s.length>12?`${s.slice(0,6)}…${s.slice(-4)}`:(s||'—')};
const localTime=(s,tz='Europe/Bucharest')=>{try{return new Date(s).toLocaleTimeString('ro-RO',{timeZone:tz,hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3})}catch{return s||'—'}};
const localDateTime=(s,tz='Europe/Bucharest')=>{try{return new Date(s).toLocaleString('ro-RO',{timeZone:tz,hour12:false,day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3})}catch{return s||'—'}};
const pnlClass=n=>'v pnl '+(Number(n||0)>=0?'pos':'neg');
function migrationTable(rows,kind){
  if(!rows.length)return '<div class="empty">Încă nu sunt date.</div>';
  const body=rows.map(r=>`<tr><td class="source">${r.source||'?'}</td><td class="sym" title="${r.name||''}">${r.symbol||r.name||'?'}</td><td class="mint" title="${r.mint||''}">${mintShort(r.mint)}</td><td>${(Number(r.age_ms||0)/1000).toFixed(1)}s</td><td>${r.dev_token_count==null?'—':r.dev_token_count}</td>${kind==='new'?`<td class="${String(r.decision).toLowerCase()}">${r.decision}</td>`:''}<td class="reason">${r.reason||'—'}</td></tr>`).join('');
  return `<table><thead><tr><th>SURSĂ</th><th>MEME</th><th>MINT</th><th>AGE MIGRARE</th><th>DEV TOKENS</th>${kind==='new'?'<th>STATUS</th>':''}<th>DE CE</th></tr></thead><tbody>${body}</tbody></table>`;
}
function openTable(rows,tz){
  if(!rows.length)return '<div class="empty">Nicio poziție PAPER deschisă.</div>';
  const body=rows.map(r=>{const m=r.metadata||{};const pnl=m.paper_pnl_usd;const ret=m.paper_return_pct;const cls=Number(pnl||0)>=0?'pos':'neg';const peak=m.exit_guard_peak_return_pct;const guard=m.exit_guard_status||'ARMED';return `<tr><td>${localDateTime(r.opened_utc,tz)}</td><td class="source">${m.source||'LEGACY'}</td><td class="sym">${r.symbol}</td><td>${money(r.wallet_budget_usd)}</td><td>${m.mark_sol==null?'—':`${Number(m.mark_sol).toFixed(6)} SOL`}</td><td class="pnl ${cls}">${pnl==null?'—':money(pnl)}</td><td class="pnl ${cls}">${ret==null?'—':`${Number(ret).toFixed(2)}%`}</td><td>${peak==null?'—':`${Number(peak).toFixed(2)}%`}</td><td class="guardstate">${guard}</td><td>${m.last_mark_utc?localTime(m.last_mark_utc,tz):'—'}</td><td><button class="sellbtn" onclick="sellPosition('${r.position_id}',this)">SELL 100%</button></td></tr>`}).join('');
  return `<table><thead><tr><th>BUY — DATA / ORA</th><th>SURSĂ</th><th>MEME</th><th>DEBIT PAPER</th><th>VALOARE QUOTE</th><th>P&L NET</th><th>RETURN</th><th>PEAK</th><th>EXIT GUARD</th><th>MARK</th><th>ACȚIUNE</th></tr></thead><tbody>${body}</tbody></table>`;
}
function tradeTable(rows,tz){
  if(!rows.length)return '<div class="empty">Niciun trade PAPER închis încă.</div>';
  const body=rows.map(r=>{const cls=Number(r.pnl_usd)>=0?'pos':'neg';const src=r.audit?.entry?.source||'LEGACY';return `<tr><td>${localDateTime(r.opened_utc,tz)}</td><td>${localDateTime(r.closed_utc,tz)}</td><td class="source">${src}</td><td class="sym">${r.symbol}</td><td>${money(r.total_entry_cost_usd)}</td><td>${money(r.net_exit_usd)}</td><td class="pnl ${cls}">${money(r.pnl_usd)}</td><td class="pnl ${cls}">${num(r.return_pct,2)}%</td><td>${(Number(r.hold_ms||0)/1000).toFixed(2)}s</td><td class="reason">${r.exit_reason}</td></tr>`}).join('');
  return `<table><thead><tr><th>BUY</th><th>SELL</th><th>SURSĂ</th><th>MEME</th><th>DEBIT</th><th>ÎNCASAT NET</th><th>P&L</th><th>RETURN</th><th>HOLD</th><th>MOTIV</th></tr></thead><tbody>${body}</tbody></table>`;
}
function renderTrading(t){
  tradingEnabled=Boolean(t&&t.enabled);const chip=document.getElementById('tradingChip');chip.className=`chip trading ${tradingEnabled?'running':'paused'}`;document.getElementById('tradingStatus').textContent=tradingEnabled?'ON':'OFF';const b=document.getElementById('controlBtn');b.textContent=tradingEnabled?'STOP':'START';b.className=`ctlbtn ${tradingEnabled?'stop':''}`;
}
function renderGuard(on){const enabled=Boolean(on);const chip=document.getElementById('guardChip');chip.className=`chip guard ${enabled?'on':'off'}`;document.getElementById('guardStatus').textContent=enabled?'ON':'OFF'}
async function toggleTrading(){const b=document.getElementById('controlBtn');b.disabled=true;try{const action=tradingEnabled?'stop':'start';const r=await fetch(`/api/control/${action}`,{method:'POST'});const d=await r.json();if(!r.ok||d.ok===false)throw new Error(d.error||`HTTP ${r.status}`);renderTrading(d.trading)}catch(e){alert(`Control PumpBurst: ${e.message}`)}finally{b.disabled=false}}
async function sellPosition(id,b){if(!confirm('SELL PAPER 100% din această poziție?'))return;b.disabled=true;try{const r=await fetch(`/api/positions/${id}/sell`,{method:'POST'});const d=await r.json();if(!r.ok||d.ok===false)throw new Error(d.detail||d.error||`HTTP ${r.status}`);await refresh()}catch(e){alert(`SELL PumpBurst: ${e.message}`)}finally{b.disabled=false}}
async function refresh(){try{const r=await fetch('/api/dashboard',{cache:'no-store'});const d=await r.json();const f=d.financial||{};const feed=d.feed||{};const openRows=d.open_positions||[];const openCount=Number(f.open_positions_count??openRows.length);document.getElementById('mode').textContent=d.mode;document.getElementById('launchpad').textContent=d.launchpad||'—';renderTrading(d.trading||{});renderGuard(d.exit_guard_enabled);const fs=String(feed.status||'idle').toLowerCase();const fc=document.getElementById('feedChip');fc.className=`chip feed ${fs}`;document.getElementById('feed').textContent=`${fs.toUpperCase()} · ${feed.events||0}`;const fe=document.getElementById('feedError');fe.textContent=feed.error||'';fe.style.display=feed.error?'block':'none';document.getElementById('clock').textContent=localTime(d.now_utc,d.timezone);document.getElementById('size').textContent=`${Number(d.buy_amount_sol||0).toFixed(3)} SOL`;const p=document.getElementById('pnl');p.textContent=money(d.paper_pnl_usd);p.className='pnl '+(Number(d.paper_pnl_usd)>=0?'pos':'neg');document.getElementById('startBalance').textContent=money(f.starting_balance_usd);document.getElementById('equity').textContent=money(f.equity_usd);const tp=document.getElementById('totalPnl');tp.textContent=money(f.total_pnl_usd);tp.className=pnlClass(f.total_pnl_usd);document.getElementById('openCount').textContent=String(openCount);document.getElementById('wl').textContent=`${f.wins||0} / ${f.losses||0}`;document.getElementById('winRate').textContent=f.win_rate_pct==null?'—':`${Number(f.win_rate_pct).toFixed(1)}%`;const detail=document.getElementById('financeDetail');const note=document.getElementById('financeNote');if(openCount>0){detail.style.display='grid';note.style.display='none'}else{detail.style.display='none';note.style.display='block'}document.getElementById('cashBalance').textContent=money(f.cash_balance_usd);document.getElementById('openCapital').textContent=money(f.open_value_usd??f.open_capital_usd);const up=document.getElementById('unrealizedPnl');up.textContent=money(f.unrealized_pnl_usd);up.className=pnlClass(f.unrealized_pnl_usd);const rp=document.getElementById('realizedPnl');rp.textContent=money(f.realized_pnl_usd);rp.className=pnlClass(f.realized_pnl_usd);document.getElementById('newWrap').innerHTML=migrationTable(d.new||[],'new');document.getElementById('selectedWrap').innerHTML=migrationTable(d.selected||[],'selected');document.getElementById('rejectedWrap').innerHTML=migrationTable(d.rejected||[],'rejected');document.getElementById('openWrap').innerHTML=openTable(openRows,d.timezone);document.getElementById('tradesWrap').innerHTML=tradeTable(d.closed_trades||[],d.timezone)}catch(e){document.getElementById('clock').textContent='API offline'}}
refresh();setInterval(refresh,1000);
</script></body></html>'''
