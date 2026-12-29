'use strict';
const CashFlow=(()=>{
  const plus=(day,n)=>new Date(Date.parse(day)+86400000*n).toISOString().slice(0,10);
  function safe(data){
    const a=data.accounts.find(x=>x.id===data.source);
    if(!a)return null;
    const reserved=data.events.filter(e=>e.account===a.id&&e.date<data.payday&&e.amount<0);
    const committed=reserved.reduce((n,e)=>n-e.amount,0);
    const remaining=a.balance-committed-a.minimum;
    return {a,reserved,committed,remaining,days:(Date.parse(data.payday)-Date.parse(data.today))/86400000};
  }
  function project(data,a,days){
    const entries=data.events.filter(e=>e.account===a.id&&e.date<plus(data.today,days));
    const points=[a.balance],ledger=[];
    let balance=a.balance;
    for(let i=0;i<days;i++){
      const date=plus(data.today,i);
      for(const e of entries.filter(e=>e.date===date)){
        balance+=e.amount;
        ledger.push({...e,balance});
      }
      points.push(balance);
    }
    const low=Math.min(...points), breach=points.findIndex(n=>n<a.minimum);
    return {ledger,points,low,balance,warning:breach<0?null:plus(data.today,Math.max(0,breach-1))};
  }
  function chart(p,a){
    const lo=Math.min(a.minimum,p.low),hi=Math.max(lo+1,a.minimum,...p.points);
    const y=n=>Math.round(84-(n-lo)*74/(hi-lo));
    const coords=p.points.map((n,i)=>[i*360/(p.points.length-1),y(n)]);
    const path=coords.map(([x,v],i)=>i?'H'+x+'V'+v:'M0 '+v).join(' ');
    return `<svg class="flow-chart" viewBox="0 0 360 96" preserveAspectRatio="none" aria-hidden="true">
      <path fill="var(--accent)" opacity=".09" d="${path} V96H0Z"/>
      <path d="M0 ${y(a.minimum)}H360" stroke="var(--muted)" stroke-dasharray="4 4"/>
      <path d="${path}" stroke="var(--accent)" stroke-width="2.5" fill="none" stroke-linejoin="round"/>
      </svg>`;
  }
  const line=(name,n)=>`<div class="line"><span>${esc(name)}</span><strong>${money(n)}</strong></div>`;
  let serial=0,days=14,selected;
  async function attach(){
    const box=$('flowHome'),id=++serial;
    if(!box)return;
    function message(text){
      box.innerHTML='<div class="panel" data-widget="safe"></div>';
      box.firstChild.textContent=text;Dashboard.arrange();
    }
    if(FolioPrivacy.active()){message('Cash flow hidden while Scramble is on.');$('dueList').textContent='Hidden while Scramble is on.';return;}
    try{
      const d=await api('cash-flow?as_of='+today());
      if(!box.isConnected||id!==serial)return;
      Dashboard.due(d);
      const s=safe(d);
      if(!s){
        box.innerHTML='<div class="panel" data-widget="safe"><h2>Safe to Spend</h2><p>Open a paycheck plan covering today to calculate spending room and forecast balances.</p><button data-go="Planning">Open planning</button></div>';Dashboard.arrange();
        return;
      }
      box.innerHTML=`<div class="panel flow-safe" data-widget="safe"><div class="flow-row"><h2>Safe to Spend</h2><small>Until ${overviewDate(d.payday)}</small></div>
        <div class="big ${s.remaining<0?'negative':'positive'}">${money(Math.max(0,s.remaining))}</div>
        <div class="flow-row"><span>${esc(s.a.name)}</span><strong>${s.remaining<0?money(-s.remaining)+' short':money(Math.floor(s.remaining/s.days))+' / day'}</strong></div>
        ${d.notes.map(n=>`<p class="plan-warning">${esc(n)}</p>`).join('')}
        <details><summary>How this is calculated</summary>
        ${line('Current balance',s.a.balance)}${line('Reserved',-s.committed)}${line('Minimum balance',-s.a.minimum)}
        ${s.reserved.map(e=>line(e.name,e.amount)).join('')}
        <p>Estimate through the day before payday. Future deposits and unspent category budgets are excluded. Completed checklist items are assumed reflected in your balance. Verify pending activity and automatic payments after syncing.</p>
        </details></div><div id="flowProjection" class="panel" data-widget="flow"></div>`;Dashboard.arrange();
      function draw(){
        const a=d.accounts.find(x=>x.id===selected)||s.a,p=project(d,a,days);
        const root=box.querySelector('#flowProjection');
        const alerts=d.accounts.filter(x=>x.id!==a.id&&project(d,x,days).warning);
        root.innerHTML=`<div class="flow-row"><h2>Cash Flow Forecast</h2>
          <select aria-label="Forecast account">${d.accounts.map(x=>`<option value="${x.id}" ${x===a?'selected':''}>${esc(x.name)}</option>`).join('')}</select></div>
          <div class="flow-ranges">${[7,14,30,60].map(n=>`<button class="secondary" data-days="${n}" aria-pressed="${n===days}">${n} days</button>`).join('')}</div>
          <div class="flow-row"><span>Projected balance</span><strong>${money(p.balance)}</strong></div>
          ${chart(p,a)}
          <div class="flow-row"><small>Now · ${money(a.balance)}</small><small>${overviewDate(plus(d.today,days-1))}</small></div>
          <div class="flow-row"><span>Low · ${money(p.low)}</span><button class="flow-min">Minimum · ${money(a.minimum)} ›</button></div>
          ${p.warning?`<div class="flow-alert" role="status">Below minimum ${p.warning===d.today?'today':'on '+overviewDate(p.warning)} · ${money(a.minimum-p.low)} short at lowest</div>`:''}
          ${alerts.map(x=>`<button class="secondary flow-alert" data-low="${x.id}">${esc(x.name)} below minimum · View ›</button>`).join('')}
          ${d.coverage<plus(d.today,days-1)?'<small>Beyond your plans, only scheduled activity is included.</small>':''}
          <details><summary>Upcoming activity (${p.ledger.length})</summary>
          <p>Estimated daily closing balances. The dashed line marks your minimum. Undated commitments are reserved at the start of each plan or today. Unassigned bills and forecast-enabled recurring entries use the paycheck account. Only scheduled income is projected. Verify duplicate schedules.</p>
          ${p.ledger.map(e=>`<div class="line"><span>${esc(e.name)}<small>${overviewDate(e.date)} · ${esc(e.kind)}</small></span><span>${money(e.amount)}<small>Balance ${money(e.balance)}</small></span></div>`).join('')||'<p>No scheduled activity.</p>'}</details>`;
        root.querySelector('select').onchange=e=>{selected=Number(e.target.value);draw();root.querySelector('select').focus({preventScroll:true})};
        root.querySelectorAll('[data-days]').forEach(b=>b.onclick=()=>{days=Number(b.dataset.days);draw();root.querySelector('[aria-pressed=true]').focus({preventScroll:true})});
        root.querySelectorAll('[data-low]').forEach(b=>b.onclick=()=>{selected=Number(b.dataset.low);draw();root.querySelector('select').focus({preventScroll:true})});
        root.querySelector('.flow-min').onclick=()=>modal('Minimum balance',
          input('amount',esc(a.name)+' ($)',(a.minimum/100).toFixed(2),'number','required min="0" step="0.01" max="1000000000"'),
          v=>api('cash-flow/minimum/'+a.id,'PUT',{cents:Math.round(Number(v.amount)*100)}));
      }
      draw();
    }catch(e){if(id===serial){message('Cash flow unavailable.');$('dueList').textContent='Bills unavailable.'}}
  }
  return {attach,safe,project};
})();
if(typeof module!=='undefined')module.exports=CashFlow;
