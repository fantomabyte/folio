'use strict';
const $=id=>document.getElementById(id), esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])), money=n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n/100), today=()=>new Date().toLocaleDateString('en-CA'), sum=(a,f)=>a.reduce((n,r)=>n+f(r),0);
let state={accounts:[],transactions:[],bills:[],audit:[],plaid:{items:[]}},page='Overview',saveAction;
let overviewPeriod='current_month', overviewSerial=0;
const overviewPeriods=[['current_month','Current Month'],['last_month','Last Month'],['last_3_months','Last 3 Months'],['last_6_months','Last 6 Months'],['current_year','Current Year'],['last_year','Previous Year']];
let txRows=[], txPage=1, txSize=25, txQuery='', txCategory='', txExcluded='all', txAccount='', txSort='date', txDirection='desc', txTransfers=false, txStart='', txEnd='', txSpending=false, requestSerial=0, searchTimer;
const routes={'Overview':'/Overview/','Transactions':'/Transactions/','Accounts':'/Accounts/','Bills':'/Bills/','Budgets':'/Budgets/','Planning':'/Planning/','Payments':'/Payments/','Recurring':'/Recurring/','Insights':'/Insights/','Reports':'/Reports/','Rules':'/Rules/','Data & settings':'/Settings/'};
const dateDisplay=v=>/^\d{4}-\d{2}-\d{2}/.test(v||'')?`${v.slice(5,7)}-${v.slice(8,10)}-${v.slice(0,4)}${v.slice(10)}`:String(v||'');
const pageFromPath=()=>Object.keys(routes).find(k=>routes[k].toLowerCase()===location.pathname.toLowerCase())||'Overview';
const pages={'Overview':['◈','A clear picture of your money.'],'Transactions':['⇄','Review and organize your financial activity.'],'Accounts':['▤','Manage balances, accounts, assets and liabilities.'],'Bills':['▦','Track upcoming obligations and payments.'],'Budgets':['◉','Plan monthly category spending.'],'Planning':['▣','Reconcile paychecks, funding accounts and card payments.'],'Payments':['⇥','Confirm bills and track manual transfers and payments.'],'Recurring':['↻','Review subscriptions and recurring activity.'],'Insights':['▥','Spending trends, savings and debt payoff.'],'Reports':['▥','Understand spending, cash flow and net worth.'],'Rules':['≡','Automate future transaction organization.'],'Data & settings':['⚙','Import, export and review changes.']};
async function api(path,method='GET',data,signal){if(FolioPrivacy.active()&&method!=='GET')throw Error('Turn off Scramble before changing data.');const r=await fetch('/api/'+path,{method,signal,headers:method==='GET'?{}:{'Content-Type':'application/json'},body:method==='GET'?undefined:JSON.stringify(data??{})});if(r.status===401&&window.FolioSession)window.FolioSession.expire();if(!r.ok){let d=await r.json().catch(()=>({detail:r.statusText}));throw Error(typeof d.detail==='string'?d.detail:JSON.stringify(d.detail));}return r.json()}
let syncTimeout;
function notice(s){
  clearTimeout(syncTimeout);
  $('notice').classList.remove('sync-result');
  $('notice').textContent=s;
}
function syncResult(text){
  notice(text);
  const box=$('notice'),close=document.createElement('button');
  close.id='dismissSync';
  close.type='button';
  close.textContent='×';
  close.setAttribute('aria-label','Dismiss sync message');
  close.onclick=()=>notice('');
  box.classList.add('sync-result');
  box.append(close);
  syncTimeout=setTimeout(()=>notice(''),8000);
}
const standalone=window.navigator.standalone===true||matchMedia('(display-mode: standalone)').matches;
document.documentElement.classList.toggle('standalone',standalone);
async function refresh(signal){
  const [workspace,plaid]=await Promise.all([
    api('workspace?period='+overviewPeriod,'GET',undefined,signal),
    api('plaid/status','GET',undefined,signal)
  ]);
  if(signal?.aborted)return;
  state={...workspace,plaid};render();Notifications.reload();if(location.pathname==="/Overview/"&&new URLSearchParams(location.search).get("inbox")==="1"){history.replaceState(history.state,"",location.pathname);if(!FolioPrivacy.active())$("alertBell").click()}}
function navigate(p,push=true){if(!routes[p])return;overviewSerial++;page=p;if(push&&(location.pathname!==routes[p]||location.hash==='#review'))history.pushState({folioPage:true},'',routes[p]);notice('');render();if(standalone&&push)window.scrollTo(0,0)}
function readDrillFilters(search=location.search){const params=new URLSearchParams(search);if(!params.has('category')&&!params.has('start')&&!params.has('end')&&!params.has('spending'))return;txCategory=params.get('category')||'';txStart=params.get('start')||'';txEnd=params.get('end')||'';txSpending=params.get('spending')==='true';txExcluded=txSpending?'':'all';txAccount='';txQuery='';txTransfers=false;txPage=1;}
window.addEventListener('popstate',()=>{if(pageFromPath()==='Transactions')readDrillFilters();navigate(pageFromPath(),false)});
page=pageFromPath();if(page==='Transactions')readDrillFilters();if(location.pathname==='/')history.replaceState({},'',routes[page]);
function panel(title,body){return `<div class="panel"><h2>${title}</h2>${body}</div>`}
function card(title,value,caption,cls=''){return `<div class="card"><small>${title}</small><span class="big ${cls}">${money(value)}</span><small>${caption}</small></div>`}
function lines(a,fn,empty='Nothing to show yet.'){return a.length?a.map(fn).join(''):`<p class="empty">${empty}</p>`}
function spendingPie(categories,start,end){
  const parts=FolioPie.slices(categories,FolioPie.palette(document.documentElement.dataset.theme),FolioPrivacy.number);if(!parts.length)return '<p class="empty">No included spending in this period.</p>';
  const description=p=>`${p.name}: ${money(p.value)} (${(p.fraction*100).toFixed(1)}%). View transactions`;
  const link=p=>esc(FolioPie.link(p.name,start,end));
  return `<div class="spending-pie"><svg viewBox="0 0 200 200" role="group" aria-label="Spending by category. Select a slice to view transactions.">${parts.map(p=>`<a href="${link(p)}" data-drill="1" data-pie-slice="1" data-dx="${p.dx}" data-dy="${p.dy}" aria-label="${esc(description(p))}"><title>${esc(description(p))}</title>${p.path?`<path d="${p.path}" fill="${p.color}"/>`:`<circle cx="100" cy="100" r="94" fill="${p.color}"/>`}</a>`).join('')}<g class="pie-highlight" aria-hidden="true" pointer-events="none"></g></svg><div class="pie-legend" aria-label="Category amounts">${parts.map(p=>`<a href="${link(p)}" data-drill="1" aria-label="${esc(description(p))}"><span class="pie-swatch" style="background:${p.color}" aria-hidden="true"></span><span>${esc(p.name)}</span><strong>${money(p.value)}</strong><small>${(p.fraction*100).toFixed(1)}%</small></a>`).join('')}</div></div>`;
}
const overviewDate=iso=>new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}).format(new Date(iso+'T00:00:00Z'));
function metricCard(key,title,value,caption){
  return `<div class="card metric-card"><small>${title}</small><span class="big ${key==='income'?'positive':''}">${money(value)}</span><button type="button" data-metric="${key}" aria-expanded="false" aria-controls="metricDetails">${caption} &gt;</button></div>`;
}
const homeIcon=path=>`<svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
function homePlot(series,from,to){
  if(FolioPrivacy.active())return '<div class="plot-empty">Chart hidden while Scramble is on</div>';
  if(!series.length)return '<div class="plot-empty">No activity in this period</div>';
  const lo=Math.min(...series.map(r=>r[1])),hi=Math.max(...series.map(r=>r[1]));
  const span=Math.max(1,Date.parse(to)-Date.parse(from));
  const points=series.map(([day,n])=>[6+308*(Date.parse(day)-Date.parse(from))/span,73-63*(n-lo)/(hi-lo||1)]);
  const last=points.at(-1),path='M'+points.map(p=>p.join(' ')).join(' L');
  return `<svg class="home-chart" aria-hidden="true" viewBox="0 0 320 84" preserveAspectRatio="none">
   <path d="M4 15H316 M4 44H316 M4 73H316" stroke="var(--line)" stroke-dasharray="4 5"/>
   <path d="${path} V80 H6Z" fill="currentColor" opacity=".12"/>
   <path d="${path}" stroke="currentColor" stroke-width="3" stroke-linejoin="round" fill="none"/>
   <circle cx="${last[0]}" cy="${last[1]}" r="5" fill="var(--panel)" stroke="currentColor" stroke-width="3"/></svg>`;
}
function homeSpend(){
 const {start,end,daily}=state.summary;
 let n=0;
 if(!daily?.length)return homePlot([],start,end);
 const series=daily.map(([day,total])=>[day,n+=total]);
 const initial=new Date(Date.parse(start)-86400000).toISOString().slice(0,10);
 return homePlot([[initial,0],...series,[end,n]],initial,end);
}
function homeWorth(rows){
 const target=$('homeWorthPlot');
 if(!target)return;
 const points=rows.slice(-30).map(r=>[r.day,r.total]);
 target.innerHTML=points.length>1?homePlot(points,points[0][0],points.at(-1)[0]):'<div class="plot-empty">History starts with two daily snapshots</div>';
}
let homeMint=true;
try{homeMint=localStorage.getItem('folio.homeStyle')!=='theme'}catch{}
function setMint(value){
 homeMint=value;
 try{localStorage.setItem('folio.homeStyle',value?'mint':'theme')}catch{}
 document.body.classList.toggle('mint',value&&document.documentElement.dataset.theme!=='contrast');
}
function toggleMint(){
 if(document.documentElement.dataset.theme==='contrast'){
   if(!$('themePreference'))navigate('Data & settings');
   $('themePreference')?.focus();
   return;
 }
 setMint(!homeMint);
 const select=$('themePreference');
 if(select){
   const change=select.onchange;
   FolioThemes.attach();
   select.onchange=change;
   if(homeMint)select.value='mint';
 }
 document.querySelectorAll('#homeStyle,.phone-date button:last-child').forEach(b=>{
   b.title=homeMint?'Use saved theme':'Use Folio mint theme';
   b.setAttribute('aria-label',b.title);
 });
}
function dateControls(){
  const date=new Date().toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric'});
  const label=document.documentElement.dataset.theme==='contrast'?'Choose theme':homeMint?'Use saved theme':'Use Folio mint theme';
  return `<div class="home-date"><button data-go="Data &amp; settings" aria-label="Settings">${homeIcon('M4 6h7m4 0h5M4 12h2m4 0h10M4 18h9m4 0h3M11 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0')}</button><strong>${esc(date)}</strong>
    <button id="homeStyle" aria-label="${label}" title="${label}">${homeIcon('M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12Z')}</button></div>`;
}
function bindHome(){
 document.querySelector('aside .phone-date')?.remove();
 const track=$('homeTrack');
 const bar=document.createElement('div');
 bar.innerHTML=dateControls();
 const mobile=bar.firstElementChild;
 mobile.className='phone-date';
 const style=mobile.querySelector('#homeStyle');
 style.removeAttribute('id');
 style.onclick=toggleMint;
 document.querySelector('aside').prepend(mobile);
 if(!track)return;
 const dots=[...document.querySelectorAll('.home-pages button')];
 const mark=i=>dots.forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
 track.onscroll=()=>mark(Math.round(track.scrollLeft/(track.children[1].offsetLeft-track.children[0].offsetLeft||1)));
 dots.forEach((b,i)=>b.onclick=()=>{track.scrollLeft=track.children[i].offsetLeft-track.children[0].offsetLeft;mark(i)});
 $('periodChoice').onchange=e=>changeOverviewPeriod(e.target.value);
 $('homeStyle').onclick=toggleMint;
 $('startReview').onclick=e=>{
   e.preventDefault();
   if(FolioPrivacy.active()){notice('Turn off Scramble to review transactions.');return}
   history.pushState({folioPage:true,review:true},'','#review');
   render();window.scrollTo(0,0);
 };
 $('worthJump').onclick=()=>$('worthHistory').scrollIntoView({block:'center'});
}
function overview(){
  const {income,expense,categories,net_worth,start,end}=state.summary;

  const pending=state.summary.pending;
  const arrow=homeIcon('M9 6l6 6-6 6');
  return `<div class="home-intro">
    ${dateControls()}
    <a class="home-review" id="startReview" href="#review">
    ${homeIcon('M6 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm2 9 3 3 5-6')}
    <span><b>Review transactions</b><small>${pending?pending+' unreviewed':'All reviewed'} · ${overviewPeriods.find(([v])=>v===overviewPeriod)[1]}</small></span>${arrow}</a></div>
    <div class="overview-top">
    <div id="homeTrack" aria-label="Financial overview" role="region">
    <div class="home-slide home-spend">
      <div class="home-label">Spending<select id="periodChoice" aria-label="Overview date range">${overviewPeriods.map(([v,l])=>`<option value="${v}" ${v===overviewPeriod?'selected':''}>${l}</option>`).join('')}</select></div>
      <span class="big">${money(expense)}</span><div id="spendPlot">${homeSpend()}</div>
      <div id="overview-range">${overviewDate(start)} – ${overviewDate(end)}</div>
      <button class="home-link" data-metric="expense" aria-expanded="false" aria-controls="metricDetails">${homeIcon('M3 6h18v13H3zM3 10h18M7 15h3')}<span>Included spending</span>${arrow}</button>
    </div>
    <div class="cards overview-metrics home-slide">
      ${metricCard('income','Income',income,'Included income')}
      ${metricCard('expense','Spending',expense,'Included spending')}
      ${metricCard('cash','Available cash',sum(state.accounts.filter(a=>a.kind==='cash'),a=>a.balance),'Cash accounts')}
      ${card('Net worth',net_worth,'Current snapshot')}
    </div>
    <div class="home-slide home-worth"><div class="home-label">Net worth</div><span class="big">${money(net_worth)}</span>
      <div id="homeWorthPlot"><div class="plot-empty">Balance history</div></div><small>Recent daily balances</small>
      <button class="home-link" id="worthJump">${homeIcon('M4 4v16h16M8 15v-3m5 3V7m5 8v-5')}<span>View net worth</span>${arrow}</button></div>
    </div>
    <div class="home-pages">${['Spending','All totals','Net worth'].map((l,i)=>`<button aria-label="${l}" aria-pressed="${i===0}"></button>`).join('')}</div>
    <section hidden class="panel metric-details" id="metricDetails" tabindex="-1"></section>
    </div>
    ${Dashboard.html()}
    <div data-widget="pie">${panel('Spending by category',spendingPie(categories,start,end))}</div>
    <div data-widget="calendar">${FolioCalendar.shell('Recurring Transactions',true,end?.slice(0,7))}</div>
    <div data-widget="worth">${panel('Net worth history','<div id="worthHistory" role="status">Loading history…</div>')}</div>
    </div><button id="customHome" class="secondary">Customize Home</button>`;
}
function bindMetrics(){
  const box=$('metricDetails');
  if(!box)return;
  const buttons=document.querySelectorAll('[data-metric]');
  let current,sequence=0;
  function close(){
    sequence++;
    box.hidden=true;
    box.replaceChildren();
    current.setAttribute('aria-expanded','false');
    current.focus();
    current=null;
  }
  async function show(button,offset=0){
    const id=++sequence,key=button.dataset.metric,cash=key==='cash';
    current=button;
    buttons.forEach(b=>b.setAttribute('aria-expanded',String(b===button)));
    box.hidden=false;
    box.innerHTML='<p role="status">Loading breakdown…</p>';
    const {start,end}=state.summary;
    let body;
    try{
      if(cash){
        const accounts=state.accounts.filter(a=>a.kind==='cash');
        body='<p>Current cash balances across all cash accounts, independent of the date filter.</p>'+
          accounts.map(a=>`<div class="line"><span>${esc(a.name)}</span><strong>${money(a.balance)}</strong></div>`).join('');
      }else{
        const result=await api('workspace/breakdown?'+new URLSearchParams({start,end,metric:key,offset}));
        if(id!==sequence||!box.isConnected)return;
        body=`<p>${overviewDate(start)} – ${overviewDate(end)} · Only included amounts count toward the total. Split transactions appear by category.</p>`+
          result.entries.map(r=>`<div class="line"><span>${esc(r.merchant)}<small>${overviewDate(r.reporting_date)} · ${esc(r.account)} · ${esc(r.category)}</small></span><strong>${money(Math.abs(r.amount))}</strong></div>`).join('')+
          (result.entries.length?'':'<p>No included transactions.</p>')+
          `<div class="toolbar">${offset?'<button class="secondary" data-prev>Previous</button>':''}${result.more?'<button class="secondary" data-next>Next</button>':''}</div>`;
      }
    }catch(e){body=`<p role="alert">${esc(e.message)}</p>`;}
    if(id!==sequence||!box.isConnected)return;
    box.innerHTML=`<div class="line"><h2>${esc(({income:'Income',expense:'Spending',cash:'Available cash'})[key])} · ${esc(button.parentElement.querySelector('.big').textContent)}</h2><button class="secondary" data-close-detail>Close</button></div>${body}`;
    box.querySelector('[data-close-detail]').onclick=close;
    for(const [selector,step] of [['[data-prev]',-25],['[data-next]',25]]){
      const b=box.querySelector(selector);
      if(b)b.onclick=()=>show(button,offset+step);
    }
    box.focus({preventScroll:true});
    box.scrollIntoView({block:'start'});
  }
  box.addEventListener('dismiss',()=>{if(current)close()});
  buttons.forEach(b=>b.onclick=()=>current===b?close():show(b));
  box.onkeydown=e=>{if(e.key==='Escape')close()};
}
async function changeOverviewPeriod(value){if(!overviewPeriods.some(([v])=>v===value))return;const serial=++overviewSerial;if(value===overviewPeriod)return;try{const workspace=await api('workspace?period='+value);if(serial!==overviewSerial||page!=='Overview')return;overviewPeriod=value;state={...workspace,plaid:state.plaid};FolioCalendar.resetOverview();render();$('periodChoice').focus({preventScroll:true})}catch(e){notice(e.message)}}
const defaultColors={'Uncategorized':'#94a3b8','Income':'#4ade80','Groceries':'#84cc16','Dining & Drinks':'#fb923c','Shopping':'#c084fc','Auto & Transport':'#60a5fa','Bills & Utilities':'#facc15','Entertainment':'#f472b6','Housing':'#2dd4bf','Gifts':'#f87171','Health & Fitness':'#38bdf8','Travel':'#818cf8','Internal Transfers':'#94a3b8','Credit Card Payment':'#94a3b8','Savings Transfer':'#94a3b8'};
const palette=['#60a5fa','#2dd4bf','#fbbf24','#c084fc','#fb7185','#a3e635','#38bdf8','#f9a8d4'];
const splitTags=v=>(v||'').split(',').map(x=>x.trim()).filter(Boolean);
function labelColor(kind,name){const custom=state.labels?.colors?.[kind]?.[name];if(/^#[0-9a-f]{6}$/i.test(custom||''))return custom;if(kind==='category'&&Object.hasOwn(defaultColors,name))return defaultColors[name];let hash=0;for(const c of name)hash=(hash*31+c.codePointAt(0))>>>0;return palette[hash%palette.length]}
function labelTextColor(color){const rgb=color.match(/[0-9a-f]{2}/gi).map(x=>parseInt(x,16)/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);return rgb[0]*0.2126+rgb[1]*0.7152+rgb[2]*0.0722>0.179?'#000000':'#ffffff'}
function labelChip(kind,name){const color=labelColor(kind,name);return `<span class="labelchip" style="--label-color:${color};--label-text:${labelTextColor(color)}" title="${esc(name)}">${kind==='category'?FolioPolish.categoryIcon(name):''}${esc(name)}</span>`}
const exclusionName=v=>v==='budget'?'Budget':v==='everything'?'Everything':'Neither';
function transactionParts(t){return t.splits?.length&&!t.split_stale?t.splits:[t]}
function categoryCell(t){const parts=transactionParts(t);return `<button type="button" class="quick-label tag-list" data-quick="category" data-tx="${t.id}" aria-label="${esc('Quick category: '+t.merchant)}">${[...new Set(parts.map(p=>p.category))].map(v=>labelChip('category',v)).join('')}</button>${t.split_stale?'<small class="negative">Split needs review</small>':t.splits?.length?`<small>${t.splits.length} allocations</small>`:''}`}
function exclusionCell(t){const values=[...new Set(transactionParts(t).map(p=>p.ignored))];return values.length>1?'<span class="chip">Mixed</span>':values[0]?`<span class="chip">${exclusionName(values[0])}</span>`:'–'}
function merchantBadge(name){return MerchantLogos.badge(name,esc)}
document.addEventListener('error',event=>{const img=event.target;if(!(img instanceof HTMLImageElement)||!img.matches('img.merchant-logo[data-merchant-initial]'))return;const span=document.createElement('span');span.className='merchant-initial';span.setAttribute('aria-hidden','true');span.textContent=img.dataset.merchantInitial||'?';img.replaceWith(span)},true);
document.addEventListener('click', event => {
  const row = event.target.closest('.tx-table tbody tr');
  if (!row || event.defaultPrevented || FolioPrivacy.active()) return;
  if (event.target.closest('button,input,label,a,select,details,textarea,[role="button"]')) return;
  if (event.target.closest('td')?.querySelector('[data-bulk-id]')) return;
  if (window.getSelection()?.toString()) return;
  const id=row.querySelector('button[data-merchant]')?.dataset.merchant;
  const t=(page==='Transactions'?txRows:state.transactions).find(x=>x.id==id);
  if(t)txEditor(t);
});
function table(ts){const bulk=page==='Transactions';return ts.length?`<div class="tablewrap"><table class="tx-table"><colgroup>${bulk?'<col class="bulk-col">':''}<col class="date-col"><col class="merchant-col"><col class="account-col"><col class="category-col"><col class="excluded-col"><col class="tags-col"><col class="notes-col"><col class="order-col"><col class="amount-col"></colgroup><thead><tr>${bulk?'<th><label class="select-page"><input type="checkbox" id="bulkSelectAll" aria-label="Select all eligible transactions on this page"><span>Select page</span></label></th>':''}<th>Date</th><th>Merchant</th><th>Account</th><th>Category</th><th>Excluded</th><th>Tags</th><th>Notes</th><th>Order No.</th><th>Amount</th></tr></thead><tbody>${ts.map(t=>`<tr>${bulk?`<td><input type="checkbox" data-bulk-id="${t.id}" aria-label="${esc('Select '+t.merchant+' '+dateDisplay(t.posted))}" ${t.splits?.length?'disabled title="Edit split individually"':''}></td>`:''}<td class="posted-on">${esc(dateDisplay(t.reporting_date||t.posted))}${t.reporting_date&&t.reporting_date!==t.posted?`<small class="muted">Posted ${esc(dateDisplay(t.posted))}</small>`:''}</td><td class="tx-name"><div class="merchant-cell">${merchantBadge(t.merchant)}<button type="button" class="open-tx" data-merchant="${t.id}" aria-label="Merchant details for ${esc(t.merchant)}" title="${esc(t.merchant)}">${esc(t.display_name||t.merchant)}</button></div></td><td class="truncate" title="${esc(t.account_name)}">${esc(t.account_name)}${/^[0-9]{4}$/.test(t.card_suffix||'')?` <small class="card-suffix" title="Card ending reported by bank">(${esc(t.card_suffix)})</small>`:''}</td><td>${categoryCell(t)}${transactionParts(t).some(part=>part.ignored)?'<small class="compact-status">Exclusion applied</small>':''}</td><td>${exclusionCell(t)}</td><td><button type="button" class="quick-label tag-list" data-quick="tags" data-tx="${t.id}" aria-label="${esc('Quick tags: '+t.merchant)}">${[...new Set(transactionParts(t).flatMap(p=>splitTags(p.tags)))].map(v=>labelChip('tag',v)).join('')||'<span class="tiny muted">+ Tags</span>'}</button></td><td class="note" title="${esc(t.note)}"><div class="note-preview">${esc(t.note)}</div></td><td class="order-cell">${amazonOrderCell(t)}</td><td class="money ${t.amount>0?'positive':''}">${money(t.amount)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="empty">No matching transactions.</p>'}
const sortOptions=[['date','Date'],['merchant','Merchant'],['account','Account'],['category','Category'],['excluded','Excluded'],['tags','Tags'],['notes','Notes'],['order','Order No.'],['amount','Amount']];
const protectedCategories=new Set(['uncategorized','internal transfer','internal transfers','credit card payment','savings transfer','savings transfers']);
function transactions(){const archived=state.labels.archived?.category||[];const cats=[...new Set([...state.labels.categories,...archived,...(txCategory?[txCategory]:[])])];
return panel('Transaction register',`<div class="toolbar tx-toolbar"><input type="search" id="search" placeholder="Search transactions" aria-label="Search transactions" maxlength="300" value="${esc(txQuery)}"><details class="filter-menu" ${txAccount||txCategory||txStart||txEnd||txSpending||txTransfers||txExcluded!=='all'?'open':''}><summary>Filters & sorting</summary><div class="toolbar"><select id="accountFilter" aria-label="Filter by account"><option value="">All Accounts</option>${state.accounts.map(a=>`<option value="${a.id}" ${String(a.id)===txAccount?'selected':''}>${esc(a.name)}${a.institution?' · '+esc(a.institution):''}</option>`).join('')}</select><select id="filter" aria-label="Filter by category"><option value="">All categories</option>${cats.map(x=>`<option value="${esc(x)}" ${x===txCategory?'selected':''}>${esc(x)}${archived.includes(x)?' (removed)':''}</option>`).join('')}</select><select id="exclude" aria-label="Filter exclusion">${[['all','All statuses'],['','Included'],['budget','Budget excluded'],['everything','Everything excluded']].map(([v,l])=>`<option value="${v}" ${v===txExcluded?'selected':''}>${l}</option>`).join('')}</select><label class="tx-control">From <input type="date" id="txStart" aria-label="Start date" value="${esc(txStart)}"></label><label class="tx-control">To <input type="date" id="txEnd" aria-label="End date" value="${esc(txEnd)}"></label><label class="tx-control"><input type="checkbox" id="txSpending" ${txSpending?'checked':''}> Included spending only</label><button type="button" class="secondary" id="clearDates">Clear dates</button><label class="tx-control"><input type="checkbox" id="transfers" ${txTransfers?'checked':''}> Transfers</label><div class="tx-sort"><label class="tx-control">Sort by <select id="sortBy" aria-label="Sort by">${sortOptions.map(([v,l])=>`<option value="${v}" ${v===txSort?'selected':''}>${l}</option>`).join('')}</select></label><button type="button" id="sortDirection" class="secondary sort-direction" title="${txDirection==='asc'?'Ascending':'Descending'} — change sort direction" aria-label="${txDirection==='asc'?'Ascending':'Descending'}; change sort direction">${txDirection==='asc'?'↑':'↓'}</button></div><label class="page-size">Rows per page <select id="pageSize" aria-label="Transactions per page">${[10,25,50,100].map(n=>`<option ${n===txSize?'selected':''}>${n}</option>`).join('')}</select></label><button class="secondary" id="labelEditor">Manage labels</button></div></details>
<label class="tx-control"><input type="checkbox" id="fullColumns"> Show all columns</label></div><div class="toolbar"><button class="secondary" id="bulkEdit" disabled>Bulk edit selected (0)</button><small>Selection is limited to the current page. Split transactions are edited individually.</small></div><p id="count" class="tiny muted" aria-live="polite"></p><div id="register"></div><div id="pagination" class="pagination"></div>`)}
async function filterTx(){const serial=++requestSerial, params=new URLSearchParams({page:txPage,size:txSize,q:txQuery,category:txCategory,excluded:txExcluded,sort:txSort,direction:txDirection,transfers:String(txTransfers)});if(txAccount)params.set('account_id',txAccount);if(txStart)params.set('start',txStart);if(txEnd)params.set('end',txEnd);if(txSpending)params.set('spending','true');if(!$('register'))return;$('count').textContent='Loading transactions…';try{const r=await api('transactions/page?'+params);if(serial!==requestSerial||page!=='Transactions'||!$('register'))return;txRows=r.transactions;txPage=r.page;$('count').textContent=r.total?`${(r.page-1)*r.size+1}–${Math.min(r.page*r.size,r.total)} of ${r.total.toLocaleString()} transactions`:'0 transactions';$('register').innerHTML=table(txRows);attachBulk();$('pagination').innerHTML=`<button class="secondary" data-tx-page="1" ${r.page===1?'disabled':''}>First</button><button class="secondary" data-tx-page="${r.page-1}" ${r.page===1?'disabled':''}>Previous</button><span>Page ${r.page} of ${r.pages}</span><button class="secondary" data-tx-page="${r.page+1}" ${r.page===r.pages?'disabled':''}>Next</button><button class="secondary" data-tx-page="${r.pages}" ${r.page===r.pages?'disabled':''}>Last</button>`}catch(e){if(serial===requestSerial&&page==='Transactions'){$('count').textContent='Could not load transactions: '+e.message; $('register').innerHTML='';$('pagination').innerHTML=''}}}
function accounts(){
  return WorkspaceUI.accounts()+plaidPanel();
}
function bills(){return panel('Upcoming bills',lines(state.bills.filter(b=>!b.paid).slice(0,5),b=>
  `<div class="line"><span>${esc(b.name)}<small>${esc(dateDisplay(b.due))}</small></span><strong>${money(b.amount)}</strong></div>`,
  'No unpaid bills.')+'<button data-go="Payments">Review detected bills</button>')+FolioCalendar.shell('Bill calendar')+panel('Bill register',lines(state.bills,b=>`<div class="line"><div><strong>${esc(b.name)}</strong><small>${esc(dateDisplay(b.due))} · ${esc(b.cadence)} · ${b.paid?'Paid':'Unpaid'}</small></div><div class="right"><strong>${money(b.amount)}</strong> <button class="ghost" data-bill="${b.id}">Edit</button></div></div>`,'No bills yet.')+'<p class="tiny muted">Recurring dates are projected in the calendar above.</p>')+fmShell()}
function settings(){return `<div class="stack">${panel('Appearance',FolioThemes.markup())}${propertyPanel()}${amazonPanel()}${gmailPanel()}${panel('Workspace','<div id="healthAlerts"></div><details id="logs"><summary>Logs</summary><div id="dataHealth"></div></details><div id="duplicateReview"></div>')}${panel('Categories and tags',`<p>Add labels, change colors, or remove labels from selection lists. Existing transaction assignments are preserved. Removed labels can be restored.</p><button class="secondary" id="labelEditor">Manage categories &amp; tags</button>`)}${panel('Import Rocket Money CSV',`<p>${(state.sandbox||state.live)?'CSV imports are disabled in connected workspaces until reconciliation is supported.':'Preview a local export before importing. Existing matching rows are skipped, and categories, notes, tags and exclusions are retained.'}</p><input type="file" id="csvfile" accept=".csv,text/csv" aria-label="Choose Rocket Money CSV"><button id="preview" class="secondary" ${(state.sandbox||state.live)?'disabled':''}>Preview import</button><div id="importResult" class="muted"></div>`)}${panel('Data export',`<p>Export your transaction register as CSV.</p><a href="/api/export">Download transactions</a>`)}${panel('Transaction edit history','<details><summary>Logs</summary>'+lines(state.audit,a=>`<div class="line"><div>Transaction #${a.tx_id}<small>${esc(dateDisplay(a.changed_at))} UTC</small></div><button class="ghost" data-undo="${a.id}">Undo</button></div>`,'No edits yet.')+'</details>')}${plaidPanel()}</div>`}
// Keep the original routes and delegated data-go handlers for every destination.
// Use the same route groups and delegated handlers on phones.
const phoneLayout = matchMedia('(max-width:700px)');
phoneLayout.addEventListener('change',Dashboard.arrange);
const phoneLabels = {Overview:'Home', Transactions:'Activity', Accounts:'Accounts', Planning:'Plan'};
function phoneMenu(nav, active) {
  const more=$('mobileMore');
  if (!$('morePages')) {
    for (const b of nav.children) {
      const label=phoneLabels[b.dataset.go];
      if(label){
        const short=document.createElement('span');
        short.className='phone-label';
        short.textContent=label;
        b.append(short);
        b.classList.add('phone-tab');
      }
    }
    nav.insertAdjacentHTML('beforeend',`<button type="button" id="morePages" popovertarget="mobileMore">
      <svg aria-hidden="true" width="20" height="19" viewBox="0 0 20 19" fill="currentColor">
      <circle cx="3" cy="10" r="2"/><circle cx="10" cy="10" r="2"/><circle cx="17" cy="10" r="2"/></svg>More</button>`);
    more.innerHTML='<button type="button" class="secondary" data-go="Rules">Transaction Rules</button>'+shellGroups.filter(([root])=>!phoneLabels[root]).map(([root,label,,...children])=>
      [root,...children].map(p=>`<button type="button" class="secondary" data-go="${esc(p)}">${esc(p===root&&root!=='Bills'?label:p)}</button>`).join('')
    ).join('');
    more.addEventListener('click',e=>{if(e.target.closest('button'))more.hidePopover()});
    phoneLayout.addEventListener('change',()=>{if(more.matches(':popover-open'))more.hidePopover()});
  }
  $('morePages').classList.toggle('active',!phoneLabels[active]);
  for(const item of more.children){
    if(item.dataset.go===page)item.setAttribute('aria-current','page');
    else item.removeAttribute('aria-current');
  }
}

// Tables are rendered asynchronously by Planning, Payments and order review.
// Only copy column headings. Keep original inputs, IDs and event bindings.
function labelPhoneTable(table){
  const headers=table.tHead?.rows[0]?.cells;
  if(!headers)return;
  for(const body of table.tBodies)for(const row of body.rows){
    for(const cell of row.cells){
      const label=headers[cell.cellIndex]?.textContent.trim();
      if(label && cell.colSpan===1)cell.dataset.column=label;
    }
  }
  table.classList.add('phone-records');
}
function preparePhoneTables(root){
  if(!phoneLayout.matches)return;
  const selector='.tablewrap table:not(.tx-table):not(.phone-records)';
  if(root.matches(selector))labelPhoneTable(root);
  root.querySelectorAll(selector).forEach(labelPhoneTable);
}
new MutationObserver(changes=>{
  if(!phoneLayout.matches)return;
  for(const change of changes)for(const node of change.addedNodes){
    if(node.nodeType===1)preparePhoneTables(node);
  }
}).observe($('content'),{childList:true,subtree:true});
phoneLayout.addEventListener('change',()=>preparePhoneTables($('content')));

const shellGroups = [
  ['Overview', 'Overview', 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z'],
  ['Transactions', 'Transactions', 'M3 7h18l-4-4M21 17H3l4 4', 'Rules'],
  ['Accounts', 'Accounts', 'M2 9l10-6 10 6H2zm3 4v5m7-5v5m7-5v5M2 21h20'],
  ['Planning', 'Planning', 'M3 5h18v16H3zM7 3v5M17 3v5M3 11h18M8 16h3', 'Budgets'],
  ['Bills', 'Bills & Payments', 'M5 3h14v18l-4-2-3 2-3-2-4 2zM9 8h6M9 12h6', 'Recurring', 'Payments'],
  ['Insights', 'Insights', 'M4 20V10m8 10V4m8 16v-6','Reports'],
  ['Data & settings', 'Settings', 'M3 7h5m4 0h9M3 17h9m4 0h5M8 5h4v4H8zM12 15h4v4h-4z']
];
function renderShell() {
  const nav = $('nav');
  const active = shellGroups.find(([root,,, ...children]) => root === page || children.includes(page));
  if (!nav.childElementCount) {
    nav.innerHTML = shellGroups.map(([root,label,path]) =>
      `<button type="button" data-go="${root}" aria-label="${label}" title="${label}"><svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg><b>${label}</b></button>`
    ).join('');
  }
  for (const button of nav.children) {
    button.classList.toggle('active', button.dataset.go === active[0]);
    if (button.dataset.go === page) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  }
  const [root,label,,...children] = active;
  const tabs = $('sectionNav');
  tabs.hidden = !children.length;
  if (tabs.dataset.root !== root) {
    tabs.dataset.root = root;
    tabs.setAttribute('aria-label',label + ' pages');
    tabs.innerHTML = children.length ? [root,...children].map(p =>
      `<button type="button" data-go="${p}">${p === 'Planning' ? 'Paycheck' : p === 'Transactions' ? 'Register' : p}</button>`
    ).join('') : '';
  }
  for (const button of tabs.children) {
    if (button.dataset.go === page) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  }
  phoneMenu(nav,root);
}
function setCompact(compact) {
  document.body.classList.toggle('compact', compact);
  const toggle = $('railToggle');
  toggle.setAttribute('aria-expanded',String(!compact));
  toggle.title = compact ? 'Expand sidebar' : 'Collapse sidebar';
  toggle.setAttribute('aria-label',toggle.title);
}
try { setCompact(localStorage.getItem('folio.compact') === '1'); } catch { setCompact(false); }
$('railToggle').onclick = () => {
  const compact = !document.body.classList.contains('compact');
  setCompact(compact);
  try { localStorage.setItem('folio.compact',compact ? '1' : '0'); } catch {}
};

function render(){
 const reviewing=page==='Overview'&&location.hash==='#review';
 document.body.classList.toggle('reviewing',reviewing);
 document.body.classList.toggle('folio-home',page==='Overview'&&!reviewing);
 document.body.classList.toggle('mint',homeMint&&document.documentElement.dataset.theme!=='contrast');
 $('mode').textContent=state.live?'Plaid Live':state.sandbox?'Plaid Sandbox':state.demo?'Demo Data':'Local Data';renderShell();$('heading').textContent=page;$('subtitle').textContent=pages[page][1];$('primary').disabled=page==='Overview'&&(!state.plaid.configured||!state.plaid.items?.length||syncBusy);$('primary').textContent=page==='Overview'?'Sync Accounts':page==='Accounts'?'+ Add account':page==='Bills'?'+ Add bill':'+ Add transaction';FolioPolish.syncAge($('lastSync'),page,state.plaid,()=>api('plaid/status'));$('primary').hidden=page==='Data & settings'||page==='Planning'||page==='Payments'||page==='Insights'||fmPages.includes(page);// Preserve the existing action, click binding and live sync timer across renders.
const actions=document.querySelector('.header-actions');
$('content').innerHTML=reviewing?'<section id="reviewRoom" aria-label="Review transactions"></section>':({'Overview':overview,'Transactions':transactions,'Accounts':accounts,'Bills':bills,'Budgets':fmShell,'Planning':FolioPlanning.shell,'Payments':FolioBills.shell,'Recurring':()=>fmShell()+FolioCalendar.shell('Recurring calendar'),'Insights':Insights.shell,'Reports':fmShell,'Rules':fmShell,'Data & settings':settings}[page])();
const destination=$('balanceSync')||document.querySelector('main > header');
if(actions.parentElement!==destination)destination.append(actions);
Review.attach();WorkspaceUI.attach();Dashboard.attach();Insights.attach();bindHome();bindMetrics();CashFlow.attach();FolioPie.attach($('content'));FolioThemes.attach();
const themeChoice=$('themePreference');
if(themeChoice){
 themeChoice.add(new Option('Folio Mint','mint'),0);
 if(document.body.classList.contains('mint'))themeChoice.value='mint';
 const applyTheme=themeChoice.onchange;
 themeChoice.onchange=()=>{
   if(themeChoice.value!=='mint')applyTheme();
   else if(document.documentElement.dataset.theme==='contrast'){
     themeChoice.value='light';applyTheme();themeChoice.value='mint';
   }
   setMint(themeChoice.value==='mint');
   bindHome();
 };
}
FolioCalendar.attach();fmAttach();FolioPlanning.attach();FolioBills.attach();if(page==='Data & settings'){gmailAttach();healthAttach();}if(page==='Transactions'){$('search').oninput=()=>{txQuery=$('search').value;txPage=1;clearTimeout(searchTimer);requestSerial++;searchTimer=setTimeout(filterTx,200)};const changed=()=>{txCategory=$('filter').value;txExcluded=$('exclude').value;txSize=Number($('pageSize').value);txAccount=$('accountFilter').value;txSort=$('sortBy').value;txTransfers=$('transfers').checked;txStart=$('txStart').value;txEnd=$('txEnd').value;txSpending=$('txSpending').checked;if(txSpending){txExcluded='';$('exclude').value=''}txPage=1;if(location.search){const p=new URLSearchParams({category:txCategory,start:txStart,end:txEnd,spending:String(txSpending)});history.replaceState({},'',routes.Transactions+'?'+p)}clearTimeout(searchTimer);filterTx()};for(const id of ['filter','exclude','pageSize','accountFilter','sortBy','transfers','txStart','txEnd','txSpending'])$(id).onchange=changed;$('clearDates').onclick=()=>{$('txStart').value='';$('txEnd').value='';$('txSpending').checked=false;changed()};$('sortDirection').onclick=()=>{txDirection=txDirection==='asc'?'desc':'asc';const b=$('sortDirection'),label=(txDirection==='asc'?'Ascending':'Descending')+'; change sort direction';b.textContent=txDirection==='asc'?'↑':'↓';b.title=label;b.setAttribute('aria-label',label);changed()};filterTx()}}
function input(name,label,value='',type='text',extra=''){return `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${extra}></label>`}
function select(name,label,value,opts){return `<label>${label}<select name="${name}">${opts.map(([v,t])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(t)}</option>`).join('')}</select></label>`}
function editFields(t={}){const category=t.category||'Uncategorized',current=splitTags(t.tags),categories=[...new Set([...state.labels.categories,category])].sort(),tags=[...new Set([...state.labels.tags,...current])].sort();return `<label>Category<select name="category" id="categorySelect">${categories.map(v=>`<option value="${esc(v)}" ${v===category?'selected':''}>${esc(v)}</option>`).join('')}</select></label><label>Tags</label><details class="tag-dropdown"><summary>${current.length?current.map(v=>labelChip('tag',v)).join(' '):'Select tags'}</summary><div class="tag-options">${tags.length?tags.map(v=>`<label><input type="checkbox" name="tag_choice" value="${esc(v)}" ${current.includes(v)?'checked':''}>${labelChip('tag',v)}</label>`).join(''):'<p>No tags yet. Add tags in Data &amp; settings.</p>'}</div></details><input type="hidden" name="tags" value="${esc(t.tags||'')}">`+select('ignored','Exclude from',t.ignored||'',[['','Neither'],['budget','Budget'],['everything','Everything']])+`<label for="txNote">Notes</label><div class="note-tools"><button type="button" class="ghost" id="emojiToggle" aria-expanded="false" aria-controls="emojiPicker">+ Emoji</button><div id="emojiPicker" hidden></div></div><textarea id="txNote" name="note" maxlength="12000">${esc(t.note||'')}</textarea>`}
function propertyPanel(){const p=state.property;return panel('Property & home equity',p?`<div class="line"><span>Estimated home value</span><strong>${money(p.value)}</strong></div><div class="line"><span>Mortgage balance</span><strong>${p.mortgage_balance===null?'Not linked':money(p.mortgage_balance)}</strong></div><div class="line"><span>Estimated equity</span><strong>${p.equity===null?'Link a mortgage':money(p.equity)}</strong></div><p class="tiny">${esc(p.source)} · as of ${esc(dateDisplay(p.as_of))}. Not an appraisal.</p><button class="secondary" id="propertyEdit">Update property</button>`:`<p>Add your estimated property value to include home equity in net worth. Your mortgage remains a liability.</p><button class="secondary" id="propertyEdit">Set property value</button>`)}
function propertyEditor(){const p=state.property||{},liabilities=state.accounts.filter(a=>a.kind==='liability'),assets=state.accounts.filter(a=>a.kind==='asset');modal('Property valuation',input('address','Property address (private)',p.address||'')+`<button type="button" class="secondary" id="zillowLookup">Look up address on Zillow ↗</button><p class="tiny">Opens Zillow in a new tab only when clicked. Copy the current estimate into the value field. No automatic lookup.</p>`+input('value','Estimated value ($)',(p.value||0)/100,'number','required min="0" step="0.01"')+input('as_of','Valuation date',p.as_of||today(),'date','required')+select('source','Source',p.source||'Manual estimate',['Manual estimate','Zillow (manually entered)','Appraisal','Tax assessment'].map(v=>[v,v]))+select('mortgage_id','Linked mortgage',String(p.mortgage_id||''),[['','None'],...liabilities.map(a=>[String(a.id),a.name])])+select('asset_id','Already-counted property asset (prevents double counting)',String(p.asset_id||''),[['','None — property is not already included'],...assets.map(a=>[String(a.id),a.name])])+`<p class="tiny">Select an existing asset only if it represents this same property. Mortgage balance is not edited.</p>${state.property?'<button type="button" class="secondary" id="propertyClear">Remove property valuation</button>':''}`,v=>api('property','POST',{...v,value:cents(v.value),mortgage_id:v.mortgage_id?Number(v.mortgage_id):null,asset_id:v.asset_id?Number(v.asset_id):null}));$('zillowLookup').onclick=()=>{const address=$('fields').querySelector('[name="address"]').value.trim();if(!address){$('formError').textContent='Enter your property address first.';return}window.open('https://www.zillow.com/homes/'+encodeURIComponent(address)+'_rb/','_blank','noopener,noreferrer')};if($('propertyClear'))$('propertyClear').onclick=async()=>{if(!confirm('Remove this property estimate from net worth?'))return;try{await api('property','DELETE');$('modal').close();await refresh()}catch(e){$('formError').textContent=e.message}}}
function labelEditor(){
  modal('Manage categories & tags',select('kind','Label type','category',[['category','Category'],['tag','Tag']])+`<label>Choose label<select id="existingLabel"></select></label>`+input('name','Label name','','text','required maxlength="200"')+input('color','Color','#60a5fa','color')+`<p id="labelStatus" class="tiny muted"></p><button type="button" class="secondary" id="removeLabel" hidden>Remove label</button>`,v=>api('labels','POST',v));
  const kind=$('fields').querySelector('[name="kind"]'),name=$('fields').querySelector('[name="name"]'),color=$('fields').querySelector('[name="color"]'),existing=$('existingLabel'),remove=$('removeLabel');
  const archived=()=>state.labels.archived?.[kind.value]||[];
  const choose=()=>{const value=existing.value,removed=archived().includes(value),protectedLabel=kind.value==='category'&&protectedCategories.has(value.toLowerCase());name.value=value;name.readOnly=!!value;color.value=value?labelColor(kind.value,value):'#60a5fa';remove.hidden=!value||removed||protectedLabel;$('labelStatus').textContent=removed?'Save to restore this label (and update its color).':protectedLabel?'System category: color can be changed, but it cannot be removed.':value?'Removing hides the label from new selection lists. History and existing rules are preserved.':'Enter a name and choose a color for the new label.';};
  const options=()=>{const active=state.labels[kind.value==='category'?'categories':'tags'];existing.innerHTML='<option value="">New label</option>'+active.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')+(archived().length?'<optgroup label="Removed labels">'+archived().map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')+'</optgroup>':'');choose()};
  kind.onchange=options;existing.onchange=choose;options();
  remove.onclick=async()=>{if(!window.confirm('Remove this label from new selection lists? Existing transaction assignments, rules and budgets will not change.'))return;remove.disabled=true;try{await api('labels/archive','POST',{kind:kind.value,name:existing.value});$('modal').close();await refresh();notice('Label removed from selection lists. Restore it in Settings.')}catch(e){$('formError').textContent=e.message}finally{remove.disabled=false}};
}
function modal(title,fields,action){$('modal').classList.toggle('tx-drawer',title==='Edit transaction');if(FolioPrivacy.active())throw Error('Turn off Scramble before editing.');$('modalTitle').textContent=title;$('fields').innerHTML=fields;$('formError').textContent='';saveAction=action;const choices=$('fields').querySelectorAll('[name=tag_choice]');if(choices.length)choices.forEach(c=>c.onchange=()=>{const values=[...choices].filter(x=>x.checked).map(x=>x.value);$('fields').querySelector('[name=tags]').value=values.join(', ');$('fields').querySelector('.tag-dropdown summary').innerHTML=values.length?values.map(v=>labelChip('tag',v)).join(' '):'Select tags'});$('modal').showModal();FolioPolish.attachEmoji($('fields'))}
function cents(v){const n=Number(v);if(!Number.isFinite(n)||Math.abs(n)>1e9)throw Error('Invalid amount');return Math.round(n*100)}
function quickLabel(t,field){
  if(t.splits?.length){splitEditor(t);return;}
  const title=field==='category'?'Quick category':'Quick tags',heading=`<p>${esc(t.merchant)} · ${money(t.amount)}</p>`;
  if(field==='category'){
    const options=[...new Set([...state.labels.categories,t.category])].sort().map(v=>[v,v]);
    modal(title,heading+select('value','Category',t.category,options)+'<label class="checkline"><input type="checkbox" name="remember"> Create a rule after saving</label>',async v=>{
      await api('transactions/'+t.id+'/quick-label','PATCH',{field,expected:t.category,value:v.value});
      if(v.remember)return ()=>fmRuleEditor({merchant:t.merchant,category:v.value});
    });
  }else{
    const current=splitTags(t.tags),choices=[...new Set([...state.labels.tags,...current])].sort();
    modal(title,heading+`<label>Tags</label><details class="tag-dropdown" open><summary>${current.length?current.map(v=>labelChip('tag',v)).join(' '):'Select tags'}</summary><div class="tag-options">${choices.map(v=>`<label><input type="checkbox" name="tag_choice" value="${esc(v)}" ${current.includes(v)?'checked':''}>${labelChip('tag',v)}</label>`).join('')||'<p>No tags yet. Add them in Settings.</p>'}</div></details><input type="hidden" name="tags" value="${esc(t.tags||'')}">`,v=>api('transactions/'+t.id+'/quick-label','PATCH',{field,expected:t.tags||'',value:v.tags}));
  }
}
document.body.addEventListener('click',e=>{const a=e.target.closest('a[data-drill]');if(!a||e.defaultPrevented||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;e.preventDefault();const href=a.getAttribute('href');history.pushState({folioPage:true},'',href);readDrillFilters(href.split('?')[1]||'');navigate('Transactions',false);});
function txEditor(t){
  if(t){
    const isSplit=!!t.splits?.length;
    modal('Edit transaction',`<h3>${esc(t.display_name||t.merchant)}</h3>
      ${t.display_name?'<small>Bank name · '+esc(t.merchant)+'</small>':''}
      <span class="big">${money(t.amount)}</span>
      <p>Posted ${esc(dateDisplay(t.posted))} · ${esc(t.account_name)}</p>
      ${input('reporting_date','Reporting date',t.reporting_date||t.posted,'date','required')}
      <button type="button" class="ghost" id="resetReportingDate">Use posted date</button>
      <p class="tiny">Sets the date for Overview, the register, monthly budgets and reports. Bank sync and paycheck planning use the posted date.</p>${isSplit?`<p class="tiny ${t.split_stale?'negative':''}">${t.split_stale?'Bank amount changed. Review the existing allocations.':'This transaction has category allocations. Edit the split to change allocated categories, tags or exclusions.'}</p>`:''}`+editFields(t)+`<p class="tiny">Opening a split or rule uses the current fields as a starting point. Save original transaction edits separately.</p><div class="tx-edit-actions"><button type="button" class="secondary" id="splitTransaction">${isSplit?'Edit split':'Split'}</button><button type="button" class="secondary" id="createFromTx">Create Rule</button></div>`,v=>{
      if(v.reporting_date===(t.reporting_date||t.posted))delete v.reporting_date;
      return api('transactions/'+t.id,'PATCH',v);
    });
    $('resetReportingDate').onclick=()=>{$('editor').elements.reporting_date.value=t.posted};
    $('splitTransaction').onclick=()=>{const values=Object.fromEntries(new FormData($('editor')));$('modal').close();splitEditor({...t,category:values.category,note:values.note,ignored:values.ignored,tags:values.tags})};
    $('createFromTx').onclick=()=>{const v=Object.fromEntries(new FormData($('editor')));$('modal').close();fmRuleEditor({merchant:t.merchant,amount:Math.abs(t.amount),direction:t.amount<0?'expense':t.amount>0?'income':'any',category:v.category,tags:v.tags,ignored:v.ignored,note:v.note})};
  }else {
    if(!state.accounts.length){navigate('Accounts');accountEditor();return}
    modal('Add transaction',select('account_id','Account',String(state.accounts[0].id),state.accounts.map(a=>[String(a.id),a.name]))+input('posted','Date',today(),'date','required')+input('merchant','Merchant','','text','required')+input('amount','Signed amount (negative = expense)','','number','required step="0.01"')+editFields(),v=>api('transactions','POST',{...v,account_id:Number(v.account_id),amount:cents(v.amount)}));
  }
}
function splitEditor(t){
  const sign=t.amount<0?-1:1, absolute=Math.abs(t.amount);
  if(!absolute){notice('A zero-amount transaction cannot be split.');return}
  const initial={category:t.category||'Uncategorized',note:'',tags:t.tags||'',ignored:t.ignored||''};
  let parts=t.splits?.length?t.splits.map(p=>({...p,amount:(Math.abs(p.amount)/100).toFixed(2)})):[{...initial,amount:(Math.floor(absolute/2)/100).toFixed(2)},{...initial,amount:(Math.ceil(absolute/2)/100).toFixed(2)}];
  modal('Split transaction',`<p>${esc(t.merchant)} · ${money(t.amount)}</p><p class="tiny">Enter positive amounts for each allocation. Folio retains the original bank charge and parent notes. The split controls category, tags, exclusions and reporting.</p><div id="splitRows"></div><div class="tx-edit-actions"><button type="button" class="secondary" id="addSplit">+ Add split</button>${t.splits?.length?'<button type="button" class="secondary" id="clearSplit">Remove split</button>':''}</div><p id="splitRemaining" role="status"></p>`,async()=>{
    readParts();
    const result=parts.map(p=>({...p,amount:cents(p.amount)*sign}));
    if(result.length<2||result.some(p=>Math.abs(p.amount)<1||p.amount*sign<=0)||sum(result,p=>p.amount)!==t.amount)throw Error('Split amounts must be positive and equal the original amount exactly.');
    return api('transactions/'+t.id+'/splits','PUT',{expected_amount:t.amount,parts:result});
  });
  function readParts(){parts=[...$('splitRows').querySelectorAll('.split-row')].map(row=>Object.fromEntries([...row.querySelectorAll('[data-part]')].map(x=>[x.dataset.part,x.value])))}
  function update(){readParts();const left=absolute-sum(parts,p=>Math.round((Number(p.amount)||0)*100));$('splitRemaining').textContent=`Remaining: ${money(left)}`;$('splitRemaining').className=left===0?'positive':'negative'}
  function draw(){
    $('splitRows').innerHTML=parts.map((p,i)=>`<fieldset class="split-row"><legend>Allocation ${i+1}</legend><div class="split-line"><label>Category<select data-part="category">${[...new Set([...state.labels.categories,p.category])].sort().map(c=>`<option value="${esc(c)}" ${p.category===c?'selected':''}>${esc(c)}</option>`).join('')}</select></label><label>Amount ($)<input data-part="amount" type="number" min="0.01" step="0.01" required value="${esc(p.amount)}"></label></div><label>Tags<input data-part="tags" maxlength="2000" value="${esc(p.tags)}"></label><label>Exclude from<select data-part="ignored">${['','budget','everything'].map(v=>`<option value="${v}" ${p.ignored===v?'selected':''}>${exclusionName(v)}</option>`).join('')}</select></label><label>Notes<input data-part="note" maxlength="12000" value="${esc(p.note)}"></label><button type="button" class="ghost" data-remove-split="${i}" ${parts.length<=2?'disabled':''}>Remove allocation</button></fieldset>`).join('');
    $('splitRows').querySelectorAll('[data-remove-split]').forEach(b=>b.onclick=()=>{readParts();parts.splice(Number(b.dataset.removeSplit),1);draw()});
    $('splitRows').querySelectorAll('input,select').forEach(e=>e.oninput=update);update();
  }
  $('addSplit').onclick=()=>{readParts();if(parts.length>=50)return;const left=absolute-sum(parts,p=>Math.round((Number(p.amount)||0)*100));parts.push({...initial,amount:left>0?(left/100).toFixed(2):''});draw()};
  if($('clearSplit'))$('clearSplit').onclick=async()=>{if(!window.confirm('Remove allocations and return to the original transaction category?'))return;try{await api('transactions/'+t.id+'/splits','PUT',{expected_amount:t.amount,parts:[]});$('modal').close();await refresh();notice('Split removed.')}catch(e){$('formError').textContent=e.message}};
  draw();
}

function accountEditor(a={}){modal(a.id?'Edit account':'Add account',input('name','Name',a.name||'','text','required')+input('institution','Institution',a.institution||'')+select('kind','Type',a.kind||'cash',[['cash','Cash / bank'],['credit','Credit card'],['investment','Investment'],['asset','Other asset'],['liability','Liability']])+input('balance','Balance (negative for debt)',(a.balance||0)/100,'number','required step="0.01"'),v=>api('accounts'+(a.id?'/'+a.id:''),a.id?'PATCH':'POST',{...v,balance:cents(v.balance)}))}
function billEditor(b={}){modal(b.id?'Edit bill':'Add bill',input('name','Name',b.name||'','text','required')+input('amount','Amount',(b.amount||0)/100,'number','required min="0" step="0.01"')+input('due','Due date',b.due||today(),'date','required')+select('cadence','Frequency',b.cadence||'monthly',[['one-time','One-time'],['weekly','Weekly'],['biweekly','Biweekly'],['monthly','Monthly'],['quarterly','Quarterly'],['annual','Annual']])+select('paid','Status',b.paid?'yes':'no',[['no','Unpaid'],['yes','Paid']]),v=>api('bills'+(b.id?'/'+b.id:''),b.id?'PATCH':'POST',{...v,amount:cents(v.amount),paid:v.paid==='yes'}))}
$('primary').onclick=()=>page==='Overview'?manualSync():page==='Accounts'?accountEditor():page==='Bills'?billEditor():txEditor();$('close').onclick=$('cancel').onclick=()=>$('modal').close();$('editor').onsubmit=async e=>{e.preventDefault();$('save').disabled=true;try{const values=Object.fromEntries(new FormData(e.target));delete values.tag_choice;const next=await saveAction(values);$('modal').close();await refresh();if(typeof next==='function')next();if(!$('reviewRoom'))notice('Saved.')}catch(err){$('formError').textContent=err.message}finally{$('save').disabled=false}};
document.body.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;let d=b.dataset;try{if(d.accountRegister){
  txAccount=d.accountRegister;
  txQuery=txCategory=txStart=txEnd='';
  txExcluded='all';
  txTransfers=true;
  txSpending=false;
  txPage=1;
  navigate('Transactions');
}
if(d.merchant){await merchantPage(Number(d.merchant));return}if(d.go){navigate(d.go);if(phoneLayout.matches)window.scrollTo(0,0)}if(d.period)await changeOverviewPeriod(d.period);if(d.quick){const t=(page==='Transactions'?txRows:state.transactions).find(t=>t.id==d.tx);if(!t)throw Error('Transaction not available; refresh and retry.');quickLabel(t,d.quick)}if(d.edit){const t=(page==='Transactions'?txRows:state.transactions).find(t=>t.id==d.edit);if(!t)throw Error('Transaction not available; refresh and retry.');txEditor(t)}if(d.txPage){txPage=Number(d.txPage);filterTx()}if(d.amazonUnlink){if(window.confirm('Remove the order reference? Existing notes will remain editable and this order will not be matched automatically again.')){await api('amazon/unlink/'+d.amazonUnlink,'POST');await refresh();notice('Order unlinked. Notes preserved.')}}if(d.amazonInvoice){const t=(page==='Transactions'?txRows:state.transactions).find(x=>x.id==d.amazonInvoice);if(t)amazonInvoice(t)}if(b.id==='amazonPreview'){await amazonPreview()}if(b.id==='propertyEdit')propertyEditor();if(b.id==='labelEditor')labelEditor();if(d.account)accountEditor(state.accounts.find(t=>t.id==d.account));if(d.bill)billEditor(state.bills.find(t=>t.id==d.bill));if(d.undo){await api('audit/'+d.undo+'/undo','POST');await refresh();notice('Edit reversed.')}if(b.id==='plaidLink'){await startLink(b)}if(d.liabilitiesConsent){await authorizeLiabilities(b,d.liabilitiesConsent)}if(d.cardSuffixes){await retrieveCardSuffixes(b,d.cardSuffixes)}if(b.id==='backfillReview'){await backfillEditor()}if(d.sync||b.id==='syncAll'){await manualSync(d.sync)}if(b.id==='preview'){const f=$('csvfile').files[0];if(!f)throw Error('Choose a CSV file first.');if(f.size>12000000)throw Error('CSV is too large.');const text=await f.text(),r=await api('import/rocketmoney','POST',{text,confirm:false});$('importResult').innerHTML=`<p>${r.rows} rows · ${r.new} new · ${r.duplicates} already imported</p><p>${esc(r.warning)}</p><button id="confirmImport">Import ${r.new} new rows</button>`;$('confirmImport').onclick=async()=>{try{const r=await api('import/rocketmoney','POST',{text,confirm:true});await refresh();notice(`Imported ${r.imported} transactions.`)}catch(err){notice(err.message)}}}}catch(err){notice(err.message)}});
let syncBusy=false;
async function manualSync(item){if(syncBusy)return;syncBusy=true;notice('');document.querySelectorAll('[data-sync],#syncAll'+(page==='Overview'?',#primary':'')).forEach(b=>b.disabled=true);try{const r=await api(item?'plaid/sync/'+encodeURIComponent(item):'plaid/sync-all','POST');await refresh();syncResult(item?'Institution synced.':r.failed?'Some accounts need attention. Check bank connections in Settings.':'Accounts synced.')}catch(err){try{await refresh()}catch{}syncResult(err.message||'Sync failed. Try again.')}finally{syncBusy=false;document.querySelectorAll('[data-sync],#syncAll'+(page==='Overview'?',#primary':'')).forEach(b=>b.disabled=!state.plaid.configured||(b.id==='primary'&&!state.plaid.items?.length))}}
async function backfillEditor(){
  const r=await api('plaid/backfill/next');
  if(!r.record){notice('No held bank records.');return}
  const t=r.record,a=state.accounts.find(x=>x.id===t.account_id);
  const choices=[['','Choose a decision'],['separate','Import as a separate bank transaction'],...r.candidates.map(x=>[String(x.id),'Link historical #'+x.id+' · '+x.merchant+' · '+x.category+' · tags: '+(x.tags||'none')+' · excluded: '+(x.ignored||'neither')+' · note: '+(x.note||'none')])];
  modal('Review historical bank record',`<p>${esc(a?.name||'Account')} · ${esc(dateDisplay(t.posted))} · ${esc(t.merchant)} · ${money(t.amount)}</p><p>${r.pending} held records. Only exact date, amount and merchant matches are offered for linking. Linking keeps historical metadata but future bank changes govern the transaction. If uncertain, cancel. ${r.truncated?'Only the first 20 exact candidates are shown.':''}</p>`+select('decision','Decision','',choices),async v=>{
    if(!v.decision)throw Error('Choose a decision');
    const candidate=r.candidates.find(x=>String(x.id)===v.decision);
    if(v.decision!=='separate'&&!candidate)throw Error('Invalid decision');
    if(!window.confirm(candidate?'Link to this existing historical transaction?':'Import this as a distinct transaction?'))throw Error('No changes saved');
    return api('plaid/backfill/resolve','POST',{external_key:t.external_key,revision:r.revision,action:candidate?'link':'separate',target_id:candidate?.id??null,target_revision:candidate?.revision??null});
  });
}
function plaidPanel(){const p=state.plaid||{items:[]};if(!p.sandbox&&!p.live)return panel('Bank connections','<p>Start the dedicated Plaid Sandbox or live workspace to connect accounts.</p>');return panel(p.live?'Plaid Live (Trial)':'Plaid Sandbox',`<p>${p.live?'Real financial data. Confirm your Plaid Dashboard still shows the free Trial plan. This app cannot verify billing status.':'Mock accounts only. No real bank credentials or financial records.'} Posted USD transactions only. Pending transactions are skipped. ${p.auto_sync_minutes?`Automatic sync every ${p.auto_sync_minutes} minutes while Folio is running. Failed connections pause until a successful manual sync. Refresh this page to see background updates.`:"Automatic sync is off."}</p>${p.configured&&(!p.live||p.items.length<10)?`<button id="plaidLink">+ Link ${p.live?'real':'test'} institution</button>`:'<p>Check credentials or connection limit.</p>'}${p.configured&&p.items.length?` <button class="secondary" id="syncAll" ${syncBusy?'disabled':''}>Sync all institutions</button>`:''}${p.items.some(x=>x.backfill_pending)?'<button class="secondary" id="backfillReview">Review held transactions</button>':''}${lines(p.items,x=>`<div class="line"><div><strong>${esc(x.institution)}</strong><small>${x.synced_at?'Last sync: '+esc(dateDisplay(x.synced_at))+' UTC':'Not yet synced'}</small>${x.backfill_pending?`<small class="negative">${x.backfill_pending} historical bank records held for review; not included in transaction totals.</small>`:''}${x.error_code?`<small class="negative">Sync failed. Retry or check Logs.</small>`:''}</div><button class="secondary" data-sync="${esc(x.item_id)}" ${p.configured&&!syncBusy?'':'disabled'}>Sync now</button>${p.configured?`<button class="secondary" data-liabilities-consent="${esc(x.item_id)}">Authorize liabilities</button>${x.has_credit?`<button class="secondary" data-card-suffixes="${esc(x.item_id)}">Retrieve card endings</button>`:''}`:''}</div>`,'No institutions linked.')}<p class="tiny muted">${p.live?`${p.items.length} locally recorded connections. Check your Plaid Dashboard for the actual cumulative count. Do not relink existing institutions. Never upgrade to a paid plan.`:'Link each test institution once.'} CSV-to-bank matching is not implemented.</p>`)}
let plaidScript;
function loadPlaid(){if(window.Plaid)return Promise.resolve();if(!plaidScript)plaidScript=new Promise((resolve,reject)=>{const s=document.createElement('script');s.src='https://cdn.plaid.com/link/v2/stable/link-initialize.js';s.onload=()=>resolve();s.onerror=()=>{plaidScript=null;s.remove();reject(Error('Could not load Plaid Link'))};document.head.appendChild(s)});return plaidScript}
async function startLink(b){if(state.live&&!window.confirm('Confirm your Plaid account is on the free Trial plan, has an unused connection slot, and you are linking an institution not already connected. Continue?'))return;b.disabled=true;try{await loadPlaid();const r=await api('plaid/link','POST');const handler=window.Plaid.create({token:r.link_token,onSuccess:async(token,metadata)=>{try{await api('plaid/exchange','POST',{public_token:token,institution:metadata.institution?.name||'Unknown institution'});await refresh();notice('Institution connected. Select Sync now to import balances and transactions.')}catch(e){notice(e.message)}finally{handler.destroy();b.disabled=false}},onExit:(error)=>{if(error)notice('Plaid Link exited: '+(error.error_code||'Unknown error'));handler.destroy();b.disabled=false}});handler.open()}catch(e){b.disabled=false;throw e}}

async function retrieveCardSuffixes(b,item){
  if(FolioPrivacy.active()||b.disabled)return;
  if(!confirm('Retrieve card endings for the last 90 days of existing credit card transactions? Only explicitly identified card endings are saved. '+(state.live?'Confirm your Plaid Dashboard still shows the free Trial plan. ': '')+'No accounts or transactions will be created.'))return;
  b.disabled=true;try{const r=await api('plaid/card-suffixes/'+encodeURIComponent(item),'POST',{confirm_trial:!!state.live});await refresh();notice(`${r.scanned} bank records scanned · ${r.matched} existing transactions matched · ${r.identified} card endings identified. Blank means the bank did not identify the card.`)}finally{b.disabled=false;}
}
let consentBusy=false;
async function authorizeLiabilities(b,item){
  if(consentBusy||FolioPrivacy.active())return;
  if(!window.confirm('Authorize read-only credit card and loan details for this existing institution? Keep all previously selected accounts and permissions. '+(state.live?'Confirm your Plaid Dashboard still shows the free Trial plan. ': '')+'No new connection will be created.'))return;
  consentBusy=true;b.disabled=true;
  const done=()=>{consentBusy=false;b.disabled=false};
  try{
    await loadPlaid();
    const r=await api('plaid/liabilities-consent/'+encodeURIComponent(item),'POST');
    const handler=window.Plaid.create({token:r.link_token,onSuccess:()=>{handler.destroy();done();notice('Authorization completed. Open Payments and retrieve liabilities to verify access.')},onExit:error=>{handler.destroy();done();notice(error?'Plaid Link exited: '+(error.error_code||'Unknown error'):'Authorization cancelled.')}});
    handler.open();
  }catch(e){done();throw e}
}

function amazonRetail(name){return /^(?:amazon(?:\.com)?|amzn)(?=\b|\d|_)/i.test(String(name).trim())&&!/\b(?:prime video|prime membership|prime subscription|amazon prime|amzn prime|amazon web services|aws|amazon pay|gift card|kindle|audible|music|fresh|whole foods)\b/i.test(name)}
function amazonOrderCell(t){
  if(t.amazon_order_id&&/^\d{3}-\d{7}-\d{7}$/.test(t.amazon_order_id)){
    const id=esc(t.amazon_order_id);
    return `<a class="order-link" href="https://www.amazon.com/gp/css/summary/edit.html?orderID=${id}" target="_blank" rel="noopener noreferrer" title="Open Amazon order ${id}">${id}</a>${t.amazon_order_stale?'<small class="negative">Bank record changed; verify link</small>':''}<button class="ghost order-unlink" data-amazon-unlink="${t.id}" title="Unlink order without changing notes" aria-label="Unlink order">×</button>`;
  }
  return t.amount<0&&amazonRetail(t.merchant)?`<button class="ghost order-link" data-amazon-invoice="${t.id}" title="Link a verified invoice">Link order</button>`:'–';
}
function amazonPanel(){return panel('Amazon order enrichment',`<p>Request your order history from Amazon, then import the retail CSV here. Unique matching USD orders enrich transaction notes automatically. No Amazon login or credentials are stored in Folio.</p><p><a href="https://www.amazon.com/gp/privacycentral/dsar/preview.html" target="_blank" rel="noopener noreferrer">Request Amazon order data</a> · <a href="https://www.amazon.com/cpe/yourpayments/transactions" target="_blank" rel="noopener noreferrer">View Amazon payment transactions</a></p><input type="file" id="amazonCsv" accept=".csv,text/csv" aria-label="Choose Amazon order history CSV"><button class="secondary" id="amazonPreview">Preview order matches</button><div id="amazonResult" class="muted"></div><p class="tiny muted">Import the CSV, not the ZIP. Split payments, refunds, changed orders and ambiguous matches require manual verification. New bank transactions can match previously imported orders on sync.</p>`)}
function gmailPanel(){return panel('Automatic Amazon email enrichment',`<p>Read only messages labeled <strong>Folio-Amazon</strong> in Gmail. Order details are processed on this server. No raw emails are retained and the mailbox is never modified.</p><div id="gmailStatus" role="status" class="muted">Checking Gmail connection…</div><div id="gmailControls"></div><div id="gmailPreview" aria-live="polite"></div><div id="gmailReview"></div>`)}
async function gmailAttach(){
  const status=$('gmailStatus'),controls=$('gmailControls'),previewBox=$('gmailPreview'),review=$('gmailReview');if(!status)return;
  try{
    const g=await api('amazon/gmail/status');if(!status.isConnected)return;
    status.textContent=!g.configured?'Not connected.':g.enabled?'Automatic sync enabled':'Automatic sync paused';
    if(g.error){const p=document.createElement('p');p.className='negative';p.textContent="Check the Gmail connection. See Logs for details.";status.append(p)}
    if(g.configured){controls.innerHTML=`<div class="toolbar"><button class="secondary" id="gmailPreviewButton">Preview recent emails</button>${g.enabled?'<button class="secondary" id="gmailSyncButton">Sync Amazon Orders</button><button class="secondary" id="gmailPauseButton">Pause automatic sync</button>':''}</div>`;
      $('gmailPreviewButton').onclick=async()=>{const b=$('gmailPreviewButton');b.disabled=true;previewBox.textContent='Checking up to 20 recent messages…';try{const r=await api('amazon/gmail/preview','POST');previewBox.innerHTML=`<p>${r.scanned} scanned · ${r.recognized} recognized · ${r.new_order_ids} new order IDs · ${r.high_confidence_messages} high-confidence messages · ${r.amount_messages||0} with amounts · ${r.item_messages||0} with items · ${r.probable_orders||0} probable orders (review required) · ${r.review_only} review-only · ${r.skipped} skipped. No orders or transactions were changed.</p>${!g.enabled?'<button id="gmailEnableButton" class="secondary">Enable automatic Gmail sync</button>':''}`;if($('gmailEnableButton'))$('gmailEnableButton').onclick=async()=>{if(!confirm('Enable read-only processing of labeled Amazon emails, historical backfill and conservative automatic order matching?'))return;try{await api('amazon/gmail/enable','POST',{enabled:true,confirm:true,preview_token:r.preview_token});await gmailAttach();notice('Amazon email sync enabled. Use Sync Amazon Orders to start now.')}catch(e){notice(e.message)}}}catch(e){previewBox.textContent=e.message}finally{b.disabled=false}};
      if($('gmailSyncButton'))$('gmailSyncButton').onclick=async()=>{const b=$('gmailSyncButton');b.disabled=true;previewBox.textContent='Processing a limited batch of labeled emails…';try{const r=await api('amazon/gmail/sync','POST');await refresh();notice(`Amazon emails: ${r.processed} processed · ${r.matched} matched · ${r.ambiguous} ambiguous. Historical scan ${r.history_complete?'complete':'continues in background'}.`)}catch(e){notice(e.message);await gmailAttach()}finally{b.disabled=false}};
      if($('gmailPauseButton'))$('gmailPauseButton').onclick=async()=>{try{await api('amazon/gmail/enable','POST',{enabled:false});await gmailAttach();notice('Amazon email sync paused.')}catch(e){notice(e.message)}};
    }
    if(g.review_count){review.innerHTML=`<h3>Order review (${g.review_count} message events)</h3><p class="tiny">Latest 50 unmatched or refund/cancellation events. Amounts may be order totals, not card charges. Verify the actual payment and use Link order on the corresponding transaction. Refunds and partial shipments are not automatically linked.</p><div class="tablewrap"><table><thead><tr><th>Order</th><th>Event</th><th>Received</th><th>Items</th><th>Reported amount</th></tr></thead><tbody>${g.review.map(o=>`<tr><td><a href="https://www.amazon.com/gp/css/summary/edit.html?orderID=${esc(o.order_id)}" target="_blank" rel="noopener noreferrer">${esc(o.order_id)}</a></td><td>${esc(o.event)}</td><td>${esc(dateDisplay(o.day))}</td><td>${esc(o.items||'Verify in Amazon')}</td><td>${o.amount===null?'Unknown':money(o.amount)}</td></tr>`).join('')}</tbody></table></div>`}else review.replaceChildren();
    const queue=document.createElement('div');queue.innerHTML=`<h3>Suggested order links</h3><p class="tiny">Up to 50 recent unlinked orders. Probable means one candidate in this review set, not a verified card charge. Verify the order invoice before linking. Refunds, differing totals and split shipments need manual review.</p>${(g.suggestions||[]).map((o,i)=>`<div class="review-order"><strong>${esc(o.order_id)}</strong> · ${esc(o.confidence)} · ${esc(dateDisplay(o.day))}<p>${esc(o.items||'Item descriptions unavailable. Verify in Amazon.')}</p><p>${o.amounts.map(money).join(' / ')||'Amount unknown'} · ${o.candidate_count} candidate(s)</p>${o.candidates.map((t,j)=>`<div class="line"><span>${esc(t.merchant)} · ${esc(t.account_name)} · ${esc(dateDisplay(t.posted))} · ${money(t.amount)}</span><button class="secondary" data-review-order="${i}" data-review-tx="${j}">Verify &amp; link</button></div>`).join('')}<button class="secondary" data-dismiss-order="${i}">Dismiss suggestion</button></div>`).join('')||'<p>No pending suggestions.</p>'}<button class="secondary" id="restoreDismissed">Restore dismissed suggestions</button>`;
    review.prepend(queue);
    queue.querySelectorAll('[data-review-order]').forEach(b=>b.onclick=()=>{try{const o=g.suggestions[Number(b.dataset.reviewOrder)],t=o.candidates[Number(b.dataset.reviewTx)];modal('Verify Amazon payment',`<p>Verify the actual card charge, order date and product descriptions in <a href="https://www.amazon.com/gp/css/summary/edit.html?orderID=${esc(o.order_id)}" target="_blank" rel="noopener noreferrer">Amazon</a> before linking.</p><p>${esc(t.account_name)} · ${esc(dateDisplay(t.posted))} · ${money(t.amount)}</p>`+input('ordered','Verified order date',o.day,'date','required')+`<label>Verified product descriptions<textarea name="items" required maxlength="12000">${esc(o.items)}</textarea></label><label class="checkline"><input type="checkbox" name="verified" required> I verified the actual charge and payment account.</label>`,v=>api('amazon/invoice/'+t.id,'POST',{order_id:o.order_id,ordered:v.ordered,amount:-t.amount,items:v.items}))}catch(e){notice(e.message)}});
    queue.querySelectorAll('[data-dismiss-order]').forEach(b=>b.onclick=async()=>{try{if(!confirm('Dismiss this order suggestion? Existing transactions are not changed.'))return;await api('amazon/gmail/dismiss','POST',{order_id:g.suggestions[Number(b.dataset.dismissOrder)].order_id});await gmailAttach()}catch(e){notice(e.message)}});
    queue.querySelector('#restoreDismissed').onclick=async()=>{try{await api('amazon/gmail/restore-dismissed','POST');await gmailAttach()}catch(e){notice(e.message)}};

  }catch(e){status.textContent=e.message}
}
async function amazonPreview(){
  const f=$('amazonCsv').files[0];if(!f)throw Error('Choose an Amazon order history CSV.');if(f.size>12000000)throw Error('CSV is too large.');
  const text=await f.text(),r=await api('amazon/import','POST',{text});
  $('amazonResult').innerHTML=`<p>${r.orders} supported orders · ${r.new_orders} new · ${r.proposed_matches} proposed matches · ${r.ambiguous} ambiguous · ${r.conflicting_orders} changed orders ignored · ${r.skipped_rows} skipped rows</p><p>Only unique amount/date candidates are matched. Existing notes are retained.</p><button id="amazonConfirm" class="secondary">Import and match orders</button>`;
  $('amazonConfirm').onclick=async()=>{try{if(!window.confirm('Import this order history and append product descriptions to uniquely matched transaction notes?'))return;const a=await api('amazon/import','POST',{text,confirm:true,digest:r.digest});await refresh();notice(`Amazon: ${a.new_orders} orders saved, ${a.matched} transactions matched. ${a.ambiguous} ambiguous orders left untouched.`)}catch(err){notice(err.message)}};
}
function amazonInvoice(t){
  modal('Link Amazon invoice',`<p>${esc(t.merchant)} · ${esc(dateDisplay(t.posted))} · ${money(t.amount)}</p><p><a href="https://www.amazon.com/your-orders/orders" target="_blank" rel="noopener noreferrer">Open your Amazon orders</a>. Verify the actual card charge (not the item subtotal) and payment account.</p>`+input('order_id','Order number','','text','required pattern="[0-9]{3}-[0-9]{7}-[0-9]{7}"')+input('ordered','Order date',t.posted,'date','required')+input('amount','Actual card charge in dollars',(-t.amount/100).toFixed(2),'number','required min="0.01" step="0.01"')+`<label>Item descriptions<textarea name="items" required maxlength="12000"></textarea></label>`,v=>api('amazon/invoice/'+t.id,'POST',{order_id:v.order_id,ordered:v.ordered,amount:cents(v.amount),items:v.items}));
}
function attachBulk(){
  const root=$('register'),all=$('bulkSelectAll'),button=$('bulkEdit');if(!root||!button)return;
  const choices=[...root.querySelectorAll('[data-bulk-id]:not(:disabled)')];
  const selected=()=>choices.filter(c=>c.checked);
  const update=()=>{const n=selected().length;button.disabled=!n||FolioPrivacy.active();button.textContent=`Bulk edit selected (${n})`;if(all){all.checked=n>0&&n===choices.length;all.indeterminate=n>0&&n<choices.length;all.disabled=!choices.length}};
  choices.forEach(c=>c.onchange=update);if(all)all.onchange=()=>{choices.forEach(c=>c.checked=all.checked);update()};
  button.onclick=()=>{try{const chosen=selected().map(c=>txRows.find(t=>t.id===Number(c.dataset.bulkId))).filter(Boolean).map(({id,category,tags,ignored})=>({id,category,tags,ignored}));if(!chosen.length)return;modal('Bulk edit transactions',`<p>Update ${chosen.length} selected transactions. Notes and amounts remain unchanged. All changes are audited.</p>`+select('category','Category','',[['','No change'],...state.labels.categories.map(x=>[x,x])])+select('ignored','Exclusion','keep',[['keep','No change'],['','Neither'],['budget','Budget'],['everything','Everything']])+select('tag_mode','Tags','keep',[['keep','No change'],['add','Add selected tags'],['replace','Replace tags (empty clears)']])+`<fieldset><legend>Tags to apply</legend>${state.labels.tags.map(t=>`<label class="checkline"><input type="checkbox" data-bulk-tag value="${esc(t)}">${esc(t)}</label>`).join('')||'<p>No tags available.</p>'}</fieldset>`,v=>{const tags=[...$('fields').querySelectorAll('[data-bulk-tag]:checked')].map(c=>c.value).join(', ');return api('transactions/bulk','POST',{selected:chosen,category:v.category||null,ignored:v.ignored==='keep'?null:v.ignored,tags:v.tag_mode==='keep'?null:tags,tag_mode:v.tag_mode==='replace'?'replace':'add'})})}catch(e){notice(e.message)}};update();
}
async function healthAttach(){
  const el=$('dataHealth');if(!el)return;
  try{const h=await api('health');if(!el.isConnected)return;const g=await api('amazon/gmail/status');if(!el.isConnected)return;
  $('healthAlerts').textContent=[!h.database_ok?'Database needs attention.':'',!h.backup.available?'No local backup found.':''].filter(Boolean).join(' ');
  const review=$('duplicateReview');
  $('logs').ontoggle=()=>{
    if(!$('logs')?.open){el.replaceChildren();return}
    el.innerHTML=`<p>Mode: ${esc($('mode').textContent)}</p><p>Database integrity: <strong>${h.database_ok?'Quick check passed':'Attention required'}</strong></p><p>Local encrypted backup: ${h.backup.available?esc(dateDisplay(h.backup.last_local))+' · '+h.backup.age_hours+' hours old · '+h.backup.count+' retained':'No automatic backup found on this host'}. This checks local backup presence, not remote replication or decryption.</p><p>Gmail: ${g.configured?(g.enabled?'Enabled':'Paused'):'Not connected'} ${g.error?' · '+esc(g.error):''}</p><h3>Bank connections</h3>${h.banks.map(b=>`<p>${esc(b.institution)} · Last success: ${esc(dateDisplay(b.synced_at)||'None')} · ${esc(b.error_code||'No recorded error')}</p>`).join('')||'<p>No connected banks.</p>'}<h3>Recent sync history</h3>${h.history.map(r=>`<p>${esc(dateDisplay(r.occurred))} UTC · ${esc(r.source)} · ${esc(r.status)} ${esc(r.code)}</p>`).join('')||'<p>History begins with this release.</p>'}<p>Gmail messages processed: ${esc(g.processed)} · Last success: ${esc(g.last_success||'None')}</p>${state.plaid.items.map(x=>`<p>${esc(x.institution)} · Attempt: ${esc(x.attempted_at||'None')}</p>`).join('')}`;
  };
  if($('logs').open)$('logs').ontoggle();
  review.innerHTML=!h.duplicates.length?'':`<h3>Possible duplicate transactions</h3><p>Same account, date, merchant and amount. These may be legitimate repeated purchases. No automatic deletions. Latest 50 groups.</p>${h.duplicates.map(d=>`<div class="line"><span>${esc(d.merchant)} · ${esc(d.account_name)} · ${esc(dateDisplay(d.posted))} · ${money(d.amount)} · ${d.count} rows</span><button class="secondary" data-duplicate="${esc(d.ids)}">View candidates</button></div>`).join('')||'<p>No exact duplicate groups found.</p>'}`;
  review.querySelectorAll('[data-duplicate]').forEach((b,i)=>b.onclick=()=>{const d=h.duplicates[i];txAccount=String(d.account_id);txQuery=d.merchant;txStart=txEnd=d.posted;txCategory='';txExcluded='all';txTransfers=true;txSpending=false;txPage=1;navigate('Transactions')});
  }catch(e){el.textContent=e.message}
}
FolioPrivacy.attach(()=>{
  Notifications.reload();
  if(FolioPrivacy.active()&&document.querySelector('.merchantSheet,.ruleForm'))$('modal').close();
  if($('reviewRoom'))Review.attach();
  if($('spendPlot'))$('spendPlot').innerHTML=homeSpend();
  if($('homeWorthPlot'))$('homeWorthPlot').replaceChildren();
  if(!FolioPrivacy.active()&&$('homeTrack'))WorkspaceUI.attach();

  Dashboard.watch();Insights.attach();CashFlow.attach();
  if(FolioPrivacy.active())$('metricDetails')?.dispatchEvent(new Event('dismiss'));
  const pie=document.querySelector('.spending-pie');
  if(pie&&state.summary){const {categories,start,end}=state.summary;pie.outerHTML=spendingPie(categories,start,end);FolioPie.attach($('content'));}
  const finance=$('fmBody');if(finance&&fmData&&finance.querySelector('.panel,.cards'))finance.innerHTML=({Budgets:fmBudgets,Recurring:fmRecurring,Reports:fmReports,Rules:fmRules,Bills:fmBills}[page])();
});
async function openWorkspace(){
  const retry=$('retryLaunch'), status=$('launchStatus');
  if(!retry||retry.disabled)return;
  retry.disabled=true;
  retry.hidden=true;
  $('primary').hidden=true;
  status.textContent='Opening Folio…';
  const controller=new AbortController();
  const slow=setTimeout(()=>{status.textContent='Still connecting to Folio…'},3000);
  const timeout=setTimeout(()=>controller.abort(),15000);
  try{
    await refresh(controller.signal);
    if(controller.signal.aborted)throw Error('Timed out');
  }catch(error){
    if(!status.isConnected){notice(error.message);return}
    status.textContent=controller.signal.aborted||error instanceof TypeError
      ?'Can’t reach Folio. Check your network and Tailscale connection, then try again.'
      :'Could not load Folio. '+error.message;
    retry.disabled=false;
    retry.hidden=false;
  }finally{
    clearTimeout(slow);
    clearTimeout(timeout);
  }
}
$('retryLaunch').onclick=openWorkspace;
MerchantLogos.load().catch(()=>{});
openWorkspace();

if(standalone){
  const viewport=window.visualViewport;
  function fitEditor(){
    if(!viewport)return;
    document.documentElement.classList.toggle("keyboard-open",viewport.scale===1&&window.innerHeight-viewport.height>120);
    const modal=$('modal');
    modal.style.setProperty('--visible-height',viewport.height+'px');
    modal.style.setProperty('--keyboard-gap',Math.max(0,window.innerHeight-viewport.height-viewport.offsetTop)+'px');
  }
  viewport?.addEventListener('resize',fitEditor);
  viewport?.addEventListener('scroll',fitEditor);
  fitEditor();
  window.addEventListener('offline',()=>{$('connectionBanner').hidden=false});
  window.addEventListener('online',()=>{$('connectionBanner').hidden=true});
  $('connectionBanner').hidden=navigator.onLine;
}
