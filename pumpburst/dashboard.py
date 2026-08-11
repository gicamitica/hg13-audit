DASHBOARD_HTML = r'''<!doctype html>
<html lang="ro">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>PumpBurst</title>
<style>
:root{color-scheme:dark;--bg:#0a0c10;--card:#11151b;--line:#222832;--text:#eef2f7;--muted:#8d98a8;--green:#27d17f;--red:#ff5c6c;--yellow:#f4c95d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.wrap{max-width:1320px;margin:0 auto;padding:24px}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px}.brand{font-size:24px;font-weight:800}.sub{color:var(--muted);margin-top:3px}.chips{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end}.chip{border:1px solid var(--line);background:var(--card);padding:8px 11px;border-radius:10px}.mode{color:var(--yellow);font-weight:800}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-bottom:18px}.title{padding:14px 16px;border-bottom:1px solid var(--line);font-weight:800;font-size:16px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:11px 14px;border-bottom:1px solid #1b2028;white-space:nowrap}th{color:var(--muted);font-size:12px;font-weight:650}tr:last-child td{border-bottom:0}.sym{font-weight:800}.muted{color:var(--muted)}.watch{color:var(--yellow)}.select{color:var(--green);font-weight:800}.reject{color:var(--red);font-weight:800}.reason{white-space:normal;min-width:280px}.empty{padding:28px;text-align:center;color:var(--muted)}.pnl.pos{color:var(--green)}.pnl.neg{color:var(--red)}
@media(max-width:900px){.grid{grid-template-columns:1fr}.top{align-items:flex-start;gap:14px;flex-direction:column}.chips{justify-content:flex-start}.card{overflow:auto}}
</style>
</head>
<body><main class="wrap">
<div class="top">
  <div><div class="brand">PumpBurst</div><div class="sub">Launch momentum · PAPER</div></div>
  <div class="chips"><div class="chip mode" id="mode">PAPER</div><div class="chip">Ora București: <b id="clock">—</b></div><div class="chip">Trade: <b id="size">—</b></div><div class="chip">P&L: <b id="pnl">$0.00</b></div></div>
</div>

<section class="card">
  <div class="title">Meme noi apărute</div>
  <div id="newWrap"></div>
</section>

<div class="grid">
  <section class="card"><div class="title">Alese de bot — și de ce</div><div id="selectedWrap"></div></section>
  <section class="card"><div class="title">Respinse — și de ce</div><div id="rejectedWrap"></div></section>
</div>
</main>
<script>
const money=n=>`$${Number(n||0).toFixed(2)}`;
const num=(n,d=1)=>Number(n||0).toFixed(d);
const localTime=(s,tz='Europe/Bucharest')=>{try{return new Date(s).toLocaleTimeString('ro-RO',{timeZone:tz,hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3})}catch{return s||'—'}};
function table(rows, kind){
  if(!rows.length) return '<div class="empty">Încă nu sunt date.</div>';
  const body=rows.map(r=>`<tr><td class="sym">${r.symbol||'?'}</td><td>${(r.age_ms/1000).toFixed(1)}s</td><td>${num(r.price_change_pct)}%</td><td>${num(r.trades_per_sec)}</td><td>${num(r.net_flow_sol_per_sec,3)} SOL/s</td>${kind==='new'?`<td class="${String(r.decision).toLowerCase()}">${r.decision}</td>`:''}<td class="reason">${r.reason||'—'}</td></tr>`).join('');
  return `<table><thead><tr><th>MEME</th><th>AGE</th><th>MOVE</th><th>TX/S</th><th>NET FLOW</th>${kind==='new'?'<th>STATUS</th>':''}<th>DE CE</th></tr></thead><tbody>${body}</tbody></table>`;
}
async function refresh(){
  try{
    const r=await fetch('/api/dashboard',{cache:'no-store'}); const d=await r.json();
    document.getElementById('mode').textContent=d.mode;
    document.getElementById('clock').textContent=localTime(d.now_utc,d.timezone);
    document.getElementById('size').textContent=money(d.trade_size_usd);
    const p=document.getElementById('pnl'); p.textContent=money(d.paper_pnl_usd); p.className='pnl '+(d.paper_pnl_usd>=0?'pos':'neg');
    document.getElementById('newWrap').innerHTML=table(d.new,'new');
    document.getElementById('selectedWrap').innerHTML=table(d.selected,'selected');
    document.getElementById('rejectedWrap').innerHTML=table(d.rejected,'rejected');
  }catch(e){document.getElementById('clock').textContent='API offline'}
}
refresh(); setInterval(refresh,1000);
</script></body></html>'''
