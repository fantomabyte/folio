'use strict';
const Insights=(()=>{
  let pendingBrief;
  let tab='Spending', range='6', category='', month='', seq=0;
  const shell=()=>'<div id="insPage" class="stack" aria-live="polite"></div>';
  const line=(name,val)=>'<div class="line"><span>'+esc(name)+'</span><strong>'+val+'</strong></div>';
  const amt=x=>money(x);
  const rate=t=>t.income?Math.round(100*(t.income-t.expense)/t.income):null;
  const pct=(a,b)=>b?Math.round(100*(a-b)/b)+'%':a?'New':'No change';
  function notes(d){
    const out=[], m=d.merchants[0],a=rate(d.current),b=rate(d.previous);
    const over=d.changes.find(x=>x.cap&&x.amount>x.cap);
    if(over)out.push(esc(over.name)+' is '+amt(over.amount-over.cap)+' over budget.');
    for(const sign of [1,-1]){
      const r=d.changes.find(x=>(x.amount-x.prior)*sign>0);
      if(r)out.push(esc(r.name)+' spending '+(sign>0?'rose':'fell')+' by '+amt(Math.abs(r.amount-r.prior))+'.');
    }
    if(a!==null&&b!==null&&a!==b)out.push('Savings rate went from '+b+'% to '+a+'%.');
    if(m)out.push(esc(m.name)+' accounted for '+Math.round(100*m.amount/d.current.expense)+'% of spending.');
    return out.length?out:['No spending changes to show.'];
  }
  const noteList=rows=>rows.map(s=>'<div class="insNote">'+s+'</div>').join('');
  function spending(d){
    const peak=Math.max(1,...d.trend.map(r=>r.amount));
    const vs=overviewDate(d.prior)+' – '+overviewDate(d.until);
    const bars=d.trend.map(r=>{
      const label=new Date(r.start+'T12:00').toLocaleString('en-US',{month:'short'});
      const url=new URLSearchParams({start:r.start,end:r.end,category,spending:'true'});
      return '<a data-drill href="/Transactions/?'+url+'" aria-label="'+r.start.slice(0,7)+' '+amt(r.amount)+'"><b>'+amt(r.amount)+'</b><i style="height:'+Math.max(2,100*r.amount/peak)+'px"></i>'+label+'</a>';
    }).join('');
    const r=rate(d.current), w=d.worth;
    return '<section class="panel"><h2>Spending trends</h2><div class="insChoices">'+
      select('span','Range',range,[['3','3 months'],['6','6 months'],['12','12 months'],['0','Year to date'],['last','Previous year']])+
      select('category','Category',category,[['','All spending'],...d.categories.map(x=>[x,x])])+
      '</div><div class="insBars">'+bars+'</div><small>Tap a month to see its transactions.</small></section>'+
      '<section class="panel"><h2>What changed</h2><small>All categories vs. '+vs+'</small>'+noteList(notes(d))+'</section>'+
      '<section class="panel"><h2>Monthly summary</h2>'+line('Income',amt(d.current.income))+line('Spending',amt(d.current.expense))+
      line('Net cash flow',amt(d.current.income-d.current.expense))+line('Savings rate',r===null?'N/A':r+'%')+
      line('Subscription spending',amt(d.subscriptions))+'<small>Includes purchases matching tracked subscription merchants and accounts.</small>'+
      line('Net worth change',w?amt(w.change):'N/A')+'<small>'+(w?overviewDate(w.start)+' – '+overviewDate(w.end):'Requires two balance snapshots.')+'</small>'+
      '<h3>Largest expenses</h3>'+ (d.top.map(x=>line(x.merchant,amt(-x.amount))).join('')||'No expenses.')+'</section>'+
      '<section class="panel"><h2>Category changes</h2><small>Compared with '+vs+'</small>'+
      d.changes.map(x=>line(x.name,amt(x.prior)+' → '+amt(x.amount)+'<small>'+pct(x.amount,x.prior)+'</small>')).join('')+'</section>';
  }
  function editor(t={}){
    const debt=tab==='Debt';
    const field=(key,label,min='0')=>input(key,label,t[key]==null?'':(t[key]/100).toFixed(2),'number','required step="0.01" min="'+min+'" inputmode="decimal"');
    modal(t.id?'Update tracker':debt?'Debt payoff':'Savings goal',
      input('name','Name',t.name||'','text','required maxlength="80"')+
      (debt?'':select('kind','Type',t.kind||'Savings',[['Savings','Savings'],['Sinking fund','Sinking fund']]))+
      field('target',debt?'Starting debt ($)':'Target ($)','0.01')+field('balance',debt?'Remaining debt ($)':'Saved so far ($)')+
      field('monthly',debt?'Regular monthly payment ($)':'Monthly contribution ($)','0.01')+
      (debt?field('apr','Fixed APR (%)')+field('extra','Extra each month ($)'):''),
      async v=>{
        const body={name:v.name.trim(),kind:v.kind||'Debt'};
        for(const k of ['balance','target','monthly','apr','extra'])body[k]=Math.round(Number(v[k]||0)*100);
        await api('insights/tracker?item='+(t.id||0),'POST',body);
      });
  }
  function plans(d){
    const debt=tab==='Debt';
    return '<section class="panel"><div class="dash-heading"><h2>'+(debt?'Debt payoff':'Goals & sinking funds')+'</h2><button id="addTrack">+ Add</button></div><p>Update balances manually. These estimates do not move money or change your budget.</p>'+
      (debt?'<small>Fixed APR, monthly interest and constant payments. Excludes fees and new charges.</small>':'')+'</section>'+
      d.trackers.map((t,i)=>{
        if((t.kind==='Debt')!==debt)return '';
        const p=t.plan,b=t.base;
        return '<section class="panel"><small>'+esc(t.kind)+'</small><h2>'+esc(t.name)+'</h2><span class="big">'+amt(t.balance)+'</span>'+
          '<progress aria-label="Progress" max="'+t.target+'" value="'+Math.max(0,debt?t.target-t.balance:t.balance)+'"></progress>'+
          (debt?line('Starting balance',amt(t.target))+line('APR',(t.apr/100).toFixed(2)+'%')+line('Monthly payment',amt(t.monthly))+line('Extra payment',amt(t.extra))+
            (p?line('Time to payoff',p.months+' months')+line('Estimated interest',amt(p.interest))+
              (b?line('Months saved',b.months-p.months)+line('Interest saved',amt(b.interest-p.interest)):'Regular payment alone exceeds the 100-year calculation limit or cannot cover interest.'):'Increase the payment to pay off within 100 years.'):
            line('Target',amt(t.target))+line('Left to save',amt(Math.max(0,t.target-t.balance)))+line('Monthly contribution',amt(t.monthly))+line('Time to goal',t.months?t.months+' months':'Goal reached'))+
          '<div class="toolbar"><button data-trackedit="'+i+'">Update</button><button class="ghost" data-trackremove="'+i+'">Remove</button></div></section>';
      }).join('');
  }
  async function attach(visible=false){
    pendingBrief?.disconnect();
    const id=++seq, brief=$('insBrief'),root=brief||$('insPage');
    if(!root)return;
    if(brief&&brief.closest(".offstage"))return;
    if(brief)$('openInsights').onclick=()=>{tab='Spending';month='';range='6';category='';navigate('Insights')};
    if(brief&&!visible&&!FolioPrivacy.active()&&window.IntersectionObserver){
      pendingBrief=new IntersectionObserver(entries=>{if(id===seq&&entries.some(e=>e.isIntersecting))attach(true)},{rootMargin:"360px"});
      pendingBrief.observe(brief);return;
    }
    if(FolioPrivacy.active()){root.textContent='Turn off Scramble to view insights.';return}
    const now=today(),last=!brief&&range==='last', period=brief?now.slice(0,7):last?(Number(now.slice(0,4))-1)+'-12':month||now.slice(0,7);
    const day=period===now.slice(0,7)?now:period+'-'+new Date(+period.slice(0,4),+period.slice(5),0).getDate();
    const load=()=>{root.textContent='Loading…';attach()};
    try{
      const d=await api('insights?'+new URLSearchParams({day,span:brief?3:last?12:range,category:brief?'':category}));
      if(id!==seq||!root.isConnected||FolioPrivacy.active())return;
      if(brief){root.innerHTML='<small>This month vs. '+overviewDate(d.prior)+' – '+overviewDate(d.until)+'</small>'+noteList(notes(d).slice(0,2));return}
      if(!d.categories.includes(category)&&category){category='';load();return}
      root.innerHTML='<div class="renewTabs">'+['Spending','Savings','Debt'].map(x=>'<button aria-pressed="'+(x===tab)+'">'+x+'</button>').join('')+'</div>'+
        (tab==='Spending'?input('period','Summary month',period,'month','min="1901-01" max="'+now.slice(0,7)+'"')+spending(d):plans(d));
      root.querySelectorAll('.renewTabs button').forEach(b=>b.onclick=()=>{tab=b.textContent;load()});
      if(tab==='Spending'){
        const field=k=>root.querySelector('[name="'+k+'"]');
        field('period').onchange=e=>{if(e.target.value&&e.target.validity.valid){month=e.target.value;if(last)range='12';load()}};
        field('span').onchange=e=>{range=e.target.value;if(last)month='';load()};
        field('category').onchange=e=>{category=e.target.value;load()};
        const bars=root.querySelector('.insBars');bars.scrollLeft=bars.scrollWidth;
      }else{
        $('addTrack').onclick=()=>editor({extra:0});
        root.querySelectorAll('[data-trackedit]').forEach(b=>b.onclick=()=>editor(d.trackers[b.dataset.trackedit]));
        root.querySelectorAll('[data-trackremove]').forEach(b=>b.onclick=async()=>{
          const t=d.trackers[b.dataset.trackremove];
          if(confirm('Remove '+t.name+' from tracking?')){
            try{await api('insights/tracker/'+t.id,'DELETE');load()}catch(e){notice(e.message)}
          }
        });
      }
    }catch(e){if(id===seq)root.textContent='Unable to load insights. '+e.message}
  }
  return {shell,attach};
})();
