'use strict';
// Loaded before app.js. Workspace functions are accessed only after startup.
let fmData=null, fmMonth='', fmDays=30, fmSerial=0;
const fmPages=['Budgets','Recurring','Reports','Rules'];
const fmFrequency=['weekly','biweekly','monthly','quarterly','annual'];
function fmShell(){if(page==="Rules"||page==="Recurring")return '<div id="fmBody" class="stack" aria-live="polite">Loading…</div>';return `<div class="toolbar"><label class="page-size">Report month <input type="month" id="fmMonth" value="${esc(fmMonth||today().slice(0,7))}"></label><label class="page-size">Forecast <select id="fmDays">${[30,60,90].map(n=>`<option value="${n}" ${fmDays===n?'selected':''}>${n} days</option>`).join('')}</select></label><button class="secondary" data-fm="reload">Refresh</button></div><div id="fmBody" class="stack" aria-live="polite"><p>Loading financial management…</p></div>`}
async function fmLoad(){const serial=++fmSerial,currentPage=page;try{const d=await api('finance?'+new URLSearchParams({month:fmMonth||today().slice(0,7),days:fmDays}));if(serial!==fmSerial||page!==currentPage||!$('fmBody'))return;fmData=d;$('fmBody').innerHTML=({Budgets:fmBudgets,Recurring:fmRecurring,Reports:fmReports,Rules:fmRules,Bills:fmBills}[page])()}catch(err){if(serial===fmSerial&&$('fmBody'))$('fmBody').textContent='Could not load financial management: '+err.message}}
function fmAttach(){if(!$('fmBody'))return;if(page==='Rules'||page==='Recurring')return fmLoad();$('fmMonth').onchange=()=>{fmMonth=$('fmMonth').value;fmLoad()};$('fmDays').onchange=()=>{fmDays=Number($('fmDays').value);fmLoad()};fmLoad()}
function fmBar(amount,total,color){amount=FolioPrivacy.number(amount);total=FolioPrivacy.number(total);const width=total>0?Math.max(0,Math.min(100,amount/total*100)):0;return `<div class="bar"><i style="width:${width}%;background:${color}"></i></div>`}
function fmBudgets(){const d=fmData,total=sum(d.budgets,x=>x.amount),spent=sum(d.budgets,x=>x.spent);return `<div class="cards">${card('Budgeted',total,'Monthly category limits')}${card('Budgeted category spending',spent,'Gross included purchases')}${card('Remaining',total-spent,'Across budgeted categories',spent>total?'negative':'positive')}${card('Other spending',d.summary.expense-spent,'Categories without a budget')}</div>${panel('Monthly category budgets',`<button data-fm="budget">+ Add or update budget</button>`+lines(d.budgets,(b,i)=>`<div class="fm-budget"><div class="line"><div>${labelChip('category',b.category)}<small>${money(b.spent)} of ${money(b.amount)} · ${money(Math.abs(b.remaining))} ${b.remaining<0?'over':'left'}</small></div><div><button class="ghost" data-fm="budget" data-i="${i}">Edit</button> <button class="ghost" data-fm="budget-delete" data-i="${i}">Remove</button></div></div>${fmBar(b.spent,b.amount,b.remaining<0?'var(--danger)':'var(--accent)')}</div>`,'Set your first monthly budget.')+`<p class="tiny">Limits repeat each month. Changing a limit also changes the historical comparison. Excluded transactions and transfer categories are omitted. Refunds do not reduce gross spending.</p>`)}`}
let recurringView='Upcoming';
const recAccount=r=>state.accounts.find(a=>a.id===r.account_id);
function recFlag(r){
  if(r.in_bills)return 'Scheduled in Bills';
  if(r.inactive)return 'Possibly inactive · Check last payment';
  if(r.increase)return 'Price up '+money(r.increase)+' · Latest '+money(-r.charges[0].amount);
  return '';
}
function fmRecurring(){
  const {tracking,recurring,suggestions}=fmData;
  const all=[...tracking.bills,...recurring].sort((a,b)=>a.upcoming.localeCompare(b.upcoming));
  const subs=recurring.filter(r=>r.kind==='subscription');
  const review=recurringView==='Review',onlySubs=recurringView==='Subscriptions';
  const annual=onlySubs?subs.reduce((n,r)=>n+r.annual,0):tracking.annual;
  const filtered=onlySubs?all.filter(r=>r.kind==='subscription'):all.filter(r=>!r.in_bills);
  const row=r=>{
    const flag=recFlag(r);
    const bill=r.kind==='bill';
    return `<button class="renewRow" data-renew="${bill?'bill':'plan'}" data-id="${r.id}">
      ${merchantBadge(r.name)}<span><b>${esc(r.name)}</b>
      <small>${overviewDate(r.upcoming)} · ${esc(r.cadence)}</small>
      ${flag?`<em>${esc(flag)}</em>`:''}</span>
      <span class="renewPrice">${r.amount>0?'+':''}${money(Math.abs(r.amount))}<small>${bill?'Bill':r.kind==='subscription'?'Subscription':r.kind==='income'?'Income':'Expense'}</small></span><i>›</i></button>`;
  };
  const candidate=(r,i,hidden=false)=>`<div class="renewCandidate">
    <div class="renewRow">${merchantBadge(r.name)}<span><b>${esc(r.name)}</b>
    <small>${esc(recAccount(r)?.name)} · ${esc(r.cadence)}</small></span><b>${money(Math.abs(r.amount))}</b></div>
    <small>${r.count} ${r.amount>0?'deposits':'payments'} · Last seen ${overviewDate(r.last)}</small>
    <small>Expected ${overviewDate(r.next_due)} · ~${money(r.annual)}/yr</small>
    <div class="rulePair">${hidden?'':`<button data-fm="suggestion" data-i="${i}">Review</button>`}
    <button class="secondary" data-renew="${hidden?'restore':'dismiss'}" data-id="${i}">${hidden?'Restore':'Dismiss'}</button></div></div>`;
  return `<section class="renew">
    <div class="renewHead"><div class="ruleTop"><b>${onlySubs?'Subscriptions':'Recurring costs'}</b>
    <button data-fm="recurring">＋ Add</button></div>
    <strong>${money(Math.round(annual/12))}</strong> / month
    <div class="renewFoot">${money(annual)} per year · Confirmed schedules</div></div>
    <div class="renewTabs">${['Upcoming','Subscriptions','Review'].map(tab=>`<button data-renew="tab" aria-pressed="${tab===recurringView}" data-view="${tab}">${tab}${tab==='Review'?' ('+suggestions.length+')':''}</button>`).join('')}</div>
    ${review?`<h2>Detected patterns</h2><small>Suggestions stay out of totals and forecasts until confirmed. Review the account and amount first.</small>
    ${lines(suggestions,(r,i)=>candidate(r,i),'No new patterns to review.')}
    ${tracking.hidden.length?`<details><summary>Dismissed (${tracking.hidden.length})</summary>${tracking.hidden.map((r,i)=>candidate(r,i,true)).join('')}</details>`:''}`:
    `<h2>${onlySubs?'Your subscriptions':'Next payments & deposits'}</h2>
    <div class="renewList">${lines(filtered,row,'No schedules yet. Check Review or tap Add.')}</div>
    <small>One upcoming date per schedule. Income is excluded from costs. Estimates use 52 weekly or 26 biweekly payments per year.</small>`}
    </section>`;
}
document.body.addEventListener('click',async e=>{
  const b=e.target.closest('button[data-renew]');
  if(!b||!fmData||page!=='Recurring')return;
  const {renew,id,view}=b.dataset;
  if(renew==='tab'){
    recurringView=view;
    $('fmBody').innerHTML=fmRecurring();
    return;
  }
  try{
    if(renew==='bill')return billEditor(state.bills.find(v=>v.id==id));
    if(renew==='plan')return fmRecurringEditor(fmData.recurring.find(v=>v.id==id));
    const hidden=renew==='dismiss';
    const item=(hidden?fmData.suggestions:fmData.tracking.hidden)[id];
    b.disabled=true;
    await api('finance/recurring-visibility','POST',{hidden,token:item.token});
    if(page==='Recurring')await fmLoad();
  }catch(err){b.disabled=false;notice(err.message)}
});
function fmBills(){const d=fmData;return panel('Unpaid past-due bills',lines(d.overdue,r=>`<div class="line"><div>${esc(r.name)}<small>${esc(dateDisplay(r.date))}</small></div><strong class="negative">${money(r.amount)}</strong></div>`,'No overdue bill records.')+`<p class="tiny">Projected recurring dates are calculated from the bill's due-date anchor. Paid status applies only to the original bill entry. Update due dates and amounts as needed.</p>`)}
function fmReports(){const d=fmData,f=d.forecast,net=d.summary.income-d.summary.expense;return `<div class="cards">${card('Income',d.summary.income,'Included positive transactions')}${card('Spending',d.summary.expense,'Gross included purchases')}${card('Net flow',net,'Income minus spending',net<0?'negative':'positive')}${card('Previous month spending',d.previous.expense,'Full previous month')}</div><div class="layout">${panel('Six-month spending trend',lines(d.trend,r=>`<div class="barrow"><span>${esc(r.month)}</span><strong>${money(r.expense)}</strong>${fmBar(r.expense,Math.max(1,...d.trend.map(x=>x.expense)),'var(--accent)')}<small>Income ${money(r.income)}</small></div>`))}${panel('Category spending',lines(d.categories.slice(0,30),r=>`<div class="barrow"><span>${labelChip('category',r.name)}</span><strong>${money(r.amount)}</strong>${fmBar(r.amount,d.summary.expense,'var(--accent)')}</div>`))}</div>${panel('Review priorities',`<div class="line"><span>Categories over budget</span><strong>${d.budgets.filter(b=>b.remaining<0).length}</strong></div><div class="line"><span>Past-due bill records</span><strong>${d.overdue.length}</strong></div><div class="line"><span>Unconfirmed recurring patterns</span><strong>${d.suggestions.length}</strong></div><div class="line"><span>Projected cash shortfall</span><strong class="${f.projected<0?'negative':''}">${money(Math.max(0,-f.projected))}</strong></div><button class="secondary" data-go="Budgets">Review budgets</button> <button class="secondary" data-go="Recurring">Review recurring payments</button>`)}${panel('Merchant spending · top 25',lines(d.merchants,r=>`<div class="line"><div class="merchant-cell">${merchantBadge(r.name)}<strong title="${esc(r.name)}">${esc(r.name)}</strong></div><strong>${money(r.amount)}</strong></div>`))}${panel('Cash-flow projection',`<div class="cards">${card('Starting cash',f.cash,'All cash account balances')}${card('Planned income',f.income,'Confirmed forecast entries')}${card('Planned outflows',f.expense+f.overdue,'Bills, overdue and forecast entries')}${card('Projected cash',f.projected,`After ${d.days} days`,f.projected<0?'negative':'positive')}</div><p>Scenario estimate, not a bank balance prediction. Include only expected cash movements; do not count both a credit-card purchase and its payment, or a bill and its duplicate recurring plan. Cash balances include savings and earmarked funds. Unplanned spending is not modeled.</p><button class="secondary" data-go="Bills">View calendar</button>`)}${panel('Net worth history',`<button data-fm="snapshot">Record current balance snapshot</button><p class="tiny">One observed snapshot per day, updated by successful bank syncs or this button. Historical asset values are not inferred from transactions.</p>`+WorkspaceUI.trend(d.snapshots)+lines(d.snapshots.slice(-10).reverse(),r=>`<div class="line"><div>${esc(dateDisplay(r.day))}<small>Cash ${money(r.cash)}</small></div><strong>${money(r.total)}</strong></div>`,'No snapshots recorded yet.'))}`}
function fmNetChart(points){if(points.length<2)return '';const values=points.map(x=>FolioPrivacy.number(x.total)),lo=Math.min(...values),hi=Math.max(...values),span=Math.max(1,hi-lo),coords=points.map((r,i)=>`${10+280*i/(points.length-1)},${90-80*(values[i]-lo)/span}`).join(' ');return `<svg class="fm-chart" viewBox="0 0 300 100" role="img" aria-label="Net worth history line chart"><polyline points="${coords}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/></svg><div class="line"><small>${esc(dateDisplay(points[0].day))} · ${money(points[0].total)}</small><small>${esc(dateDisplay(points.at(-1).day))} · ${money(points.at(-1).total)}</small></div>`}
const matchLabels={exact:'Merchant is',contains:'Merchant contains',description:'Description contains'};
function ruleScope(r){
  const account=state.accounts.find(a=>a.id===r.account_id)?.name;
  const amount=r.amount!=null?money(r.amount):r.minimum!=null&&r.maximum!=null?money(r.minimum)+' – '+money(r.maximum):
    r.minimum!=null?'From '+money(r.minimum):r.maximum!=null?'Up to '+money(r.maximum):'';
  return [matchLabels[r.match_on],account||'All accounts',r.direction==='any'?'':r.direction,amount].filter(Boolean).join(' · ');
}
function ruleActions(r){
  return [r.alias?'Rename to '+r.alias:'',r.category,r.tags,r.ignored?'Exclude from '+r.ignored:'',r.note?'Add note':''].filter(Boolean).join(' · ');
}
function fmRules(){
  const rules=fmData.rules.slice().sort((a,b)=>Number(a.amount==null)-Number(b.amount==null));
  return `<div class="panel automations"><div class="ruleTop"><div><h2>Transaction rules</h2>
    <small>${rules.filter(r=>r.enabled).length} active · First match wins</small></div>
    <button data-fm="rule">+ New rule</button></div>
    ${lines(rules,r=>`<div class="ruleItem">${merchantBadge(r.merchant)}
      <div><b>${esc(r.merchant)}</b>${r.enabled?'':' · Paused'}
      <small>${esc(ruleScope(r))}</small><strong>→ ${esc(ruleActions(r))}</strong></div>
      <button class="ghost" data-fm="rule" data-i="${fmData.rules.indexOf(r)}">Edit</button></div>`,
      'Create a rule to categorize new transactions automatically.')}
    <p class="tiny">Rules run in this order on new, unclassified transactions without tags, notes, exclusions or splits. Exact amounts come first. You can preview existing matches before saving.</p></div>`;
}
function fmBudgetEditor(b={}){const cats=[...new Set([...state.labels.categories,...(b.category?[b.category]:[])])].filter(x=>!['Internal Transfers','Credit Card Payment','Savings Transfer'].includes(x));modal('Monthly category budget',select('category','Category',b.category||cats[0],cats.map(x=>[x,x]))+input('amount','Monthly limit ($)',b.amount?b.amount/100:'','number','required min="0.01" step="0.01"'),v=>api('finance/budget','POST',{category:v.category,amount:cents(v.amount)}));if(b.category)$('fields').querySelector('[name=category]').disabled=true; // disabled fields are omitted; preserve original key below
if(b.category)saveAction=v=>api('finance/budget','POST',{category:b.category,amount:cents(v.amount)});}
function fmRecurringEditor(r={}){
  const kind=r.kind==='subscription candidate'?'subscription':r.kind||'expense';
  const recent=r.charges?.[0];
  const flag=recFlag(r);
  const latest=recent&&r.amount!==recent.amount;
  modal(r.id?'Payment details':'Confirm recurring payment',
    `<div class="ruleForm renewForm">
     ${r.id?`<div class="renewDetail"><b>${esc(r.name)}</b>
       <small>Next · ${overviewDate(r.upcoming)} · ${money(r.annual)}/yr</small>
       ${flag?`<strong>${esc(flag)}</strong>`:''}
       ${recent?`<details><summary>Last posted ${overviewDate(recent.day)}</summary>
       ${r.charges.map(c=>`<div class="ruleTop">${overviewDate(c.day)}<b>${money(c.amount)}</b></div>`).join('')}</details>`:''}
       ${latest?`<button type="button" id="renewUse">Use latest amount · ${money(Math.abs(recent.amount))}</button>`:''}</div>`:''}
     ${input('name','Name',r.name||'','text','required maxlength="300"')}
     ${input('merchant','Bank merchant for tracking',r.merchant||r.name||'','text','maxlength="300" placeholder="Same as name"')}
     ${select('kind','Type',kind,[['subscription','Subscription'],['expense','Expense'],['income','Income']])}
     ${select('account_id','Payment account',String(r.account_id||''),[['','Paycheck account / unspecified'],...state.accounts.filter(a=>['cash','credit'].includes(a.kind)||a.id===r.account_id).map(a=>[String(a.id),a.name])])}
     ${input('amount','Amount ($)',r.amount?Math.abs(r.amount)/100:'','number','required min="0.01" step="0.01"')}
     ${input('next_due',r.id?'Schedule start':'Next expected date',r.next_due||today(),'date','required')}
     ${select('cadence','Frequency',r.cadence||'monthly',fmFrequency.map(x=>[x,x]))}
     ${select('forecast','Cash Flow Forecast & Safe to Spend',r.forecast?'yes':'no',[['no','Track only'],['yes','Include cash movement']])}
     <small id="renewHelp"></small>
     ${r.id?'<button type="button" class="ghost" id="renewRemove">Remove schedule</button>':''}</div>`,
    v=>api('finance/recurring'+(r.id?'/'+r.id:''),r.id?'PATCH':'POST',
      {...v,amount:cents(v.amount)*(v.kind==='income'?1:-1),account_id:Number(v.account_id)||null,forecast:v.forecast==='yes'}));
  const f=$('editor').elements;
  if(!r.kind&&recurringView==='Subscriptions')f.kind.value='subscription';
  function checkAccount(){
    const a=state.accounts.find(x=>x.id==f.account_id.value);
    const card=a&&a.kind!=='cash';
    f.forecast.options[1].disabled=!!card;
    if(card)f.forecast.value='no';
    $('renewHelp').textContent=card?'Track card purchases here. Plan the card payment separately to avoid counting it twice.':'Include only cash movements not already scheduled in Bills. Safe to Spend uses the active paycheck account.';
  }
  f.account_id.onchange=checkAccount;
  checkAccount();
  if($('renewUse'))$('renewUse').onclick=()=>{f.amount.value=(Math.abs(recent.amount)/100).toFixed(2);$('renewUse').textContent='Amount updated · Save to confirm'};
  if($('renewRemove'))$('renewRemove').onclick=async()=>{
    if(!confirm('Remove this schedule from Folio? This will not cancel a subscription at the merchant or delete transactions.'))return;
    try{await api('finance/recurring/'+r.id,'DELETE');$('modal').close();await refresh()}
    catch(err){$('formError').textContent=err.message}
  };
}
function fmRuleEditor(r={}){
  const dollars=(field,label)=>input(field,label,r[field]==null?'':(r[field]/100).toFixed(2),'number','min="0" step="0.01" placeholder="Any"');
  const body=v=>{
    const result={...v,account_id:Number(v.account_id)||null,enabled:v.enabled==='yes',apply_historical:v.apply_historical==='yes'};
    for(const k of ['minimum','maximum','amount'])result[k]=v[k]===''?null:cents(v[k]);
    return result;
  };
  modal(r.id?'Edit rule':'New transaction rule',
    '<div class="ruleForm"><b>When</b>'+
    select('match_on','Match by',r.match_on||'exact',Object.entries(matchLabels))+
    input('merchant','Merchant or description',r.merchant||'','text','required maxlength="300"')+
    '<small>Descriptions use bank text captured on new syncs.</small>'+
    select('account_id','Account',String(r.account_id||''),[['','All accounts'],...state.accounts.map(a=>[String(a.id),a.name])])+
    select('direction','Direction',r.direction||'any',[['any','Any'],['income','Income'],['expense','Expense']])+
    '<div class="rulePair">'+dollars('minimum','Min ($)')+dollars('maximum','Max ($)')+'</div>'+
    dollars('amount','Exact amount ($) instead of range')+
    '<b>Then</b>'+select('category','Set category',r.category||'',[['','Keep current category'],...[...new Set([...state.labels.categories,r.category].filter(Boolean))].map(x=>[x,x])])+
    input('alias','Display name',r.alias||'','text','maxlength="300" placeholder="Keep original"')+
    input('tags','Tags (comma-separated)',r.tags||'')+
    `<label>Notes<textarea name="note" maxlength="12000">${esc(r.note||'')}</textarea></label>`+
    select('ignored','Exclusion',r.ignored||'',[['','Included'],['budget','Budget'],['everything','Everything']])+
    select('enabled','Status',r.enabled===0?'no':'yes',[['yes','Active'],['no','Paused']])+
    `<label class="checkline"><input type="checkbox" name="apply_historical" value="yes"> Apply to matching history</label>
    <small>Off by default. Applying to history replaces tags and exclusions, even when blank. Blank notes keep existing notes.</small>
    <button type="button" class="secondary" id="checkRule">Preview matches</button><div id="rulePreview" aria-live="polite"></div>
    ${r.id?'<button type="button" id="deleteRule" class="ghost">Delete rule</button>':''}</div>`,
    async v=>{
      const data=body(v);
      if(data.apply_historical){
        const result=await preview(data);
        if(!confirm(summary(result)+' Replace tags and exclusions on these transactions and save?'))throw Error('Rule not saved');
        data.preview_digest=result.digest;
      }
      return api('finance/rule'+(r.id?'/'+r.id:''),r.id?'PATCH':'POST',data);
    });
  const box=$('rulePreview');
  const summary=p=>p.historical_matches+' matches · '+p.historical_changes+' changes · '+p.split_skipped+' splits skipped · '+p.previously_classified+' previously classified · '+p.notes_replaced+' notes replaced.';
  let serial=0;
  $('fields').querySelector('.ruleForm').oninput=()=>{serial++;box.replaceChildren()};
  async function preview(data){
    const request=++serial;
    const p=await api('finance/rule/preview','POST',{...data,apply_historical:true});
    if(request!==serial||!box.isConnected)throw Error('Rule changed. Preview again.');
    box.innerHTML='<b>'+summary(p)+'</b>'+(data.apply_historical?'':'<p>Illustration only. History will stay unchanged.</p>')+
      p.examples.map(t=>`<p>${overviewDate(t.posted)} · ${money(t.amount)}<br>${esc(t.merchant)} · ${esc(t.category)} → ${esc(ruleActions(data))}</p>`).join('');
    return p;
  }
  $('checkRule').onclick=async()=>{
    try{await preview(body(Object.fromEntries(new FormData($('editor')))));box.scrollIntoView({block:'nearest'})}
    catch(e){box.textContent=e.message}
  };
  if($('deleteRule'))$('deleteRule').onclick=async()=>{
    if(!confirm('Delete this rule? Past transactions will keep their changes.'))return;
    try{await api('finance/rule/'+r.id,'DELETE');$('modal').close();await refresh()}
    catch(e){$('formError').textContent=e.message}
  };
}

async function merchantPage(id){
  const source=$('content').firstElementChild;
  if(FolioPrivacy.active())return;
  const d=await api('merchant/'+id);
  if(FolioPrivacy.active()||$('modal').open||!source?.isConnected)return;
  const months=Object.entries(d.months),max=Math.max(1,...Object.values(d.months));
  const alias=d.history.find(t=>t.id===id)?.alias;
  modal('Merchant details',`<section class="merchantSheet">
    <div class="merchantTitle">${merchantBadge(d.name)}<h2>${esc(alias||d.name)}</h2>
    ${alias?'<small>'+esc(d.name)+'</small>':''}</div>
    <button type="button" class="ghost" id="merchantEdit">Edit this transaction ›</button>
    <div class="merchantStats"><small>Spent this month</small><strong>${money(months.at(-1)[1])}</strong>
    <div class="monthBars">${months.map(([month,n])=>`<div title="${money(n)}"><small>${n?'$'+Math.round(n/100):''}</small><i style="height:${n?Math.max(3,n/max*68):2}px"></i>${overviewDate(month+'-01').slice(0,3)}</div>`).join('')}</div>
    <div class="rulePair"><div><small>This year</small><b>${money(d.year)}</b></div><div><small>Average this year</small><b>${money(d.average)}</b></div></div></div>
    <div class="ruleTop"><b>Default category</b><button id="merchantDefault" type="button" class="ghost">${esc(d.default||'Set default')} ›</button></div>
    ${d.rules.map((r,i)=>`<button class="merchantRule" type="button" data-related="${i}">${r.enabled?'':'Paused · '}${esc(r.merchant)} → ${esc(ruleActions(r))}<small>${esc(ruleScope(r))}</small></button>`).join('')}
    <button type="button" id="merchantNew" class="secondary">+ New rule</button>
    <h3>Transactions</h3>${d.history.map(t=>`<div class="ruleTop"><div>${overviewDate(t.day)}<small>${esc(t.account)} · ${t.split?'Split':esc(t.category)}</small></div><b>${money(t.amount)}</b></div>`).join('')}</section>`,()=>{throw Error('Choose a rule to edit')});
  function edit(rule){$('modal').close();fmRuleEditor(rule||{merchant:d.name})}
  $('merchantEdit').onclick=async()=>{
    try{
      const tx=await api('review/'+id+'?include_reviewed=true');
      if(!$('merchantEdit')||!$('modal').open||FolioPrivacy.active())return;
      $('modal').close();txEditor(tx);
    }catch(e){$('formError').textContent=e.message}
  };
  $('merchantNew').onclick=()=>edit();
  $('merchantDefault').onclick=()=>edit(d.rules.find(r=>r.enabled&&r.match_on==='exact'&&r.direction==='any'&&[r.account_id,r.minimum,r.maximum,r.amount].every(x=>x==null)));
  document.querySelectorAll('[data-related]').forEach(b=>b.onclick=()=>edit(d.rules[b.dataset.related]));
}
document.body.addEventListener('click',async e=>{const b=e.target.closest('button[data-fm]');if(!b)return;const d=b.dataset,i=Number(d.i),r=fmData;if(!r&&d.fm!=='reload')return;try{if(d.fm==='reload')return fmLoad();if(d.fm==='budget')return fmBudgetEditor(r.budgets[i]);if(d.fm==='recurring')return fmRecurringEditor(r.recurring[i]);if(d.fm==='suggestion')return fmRecurringEditor(r.suggestions[i]);if(d.fm==='rule')return fmRuleEditor(r.rules[i]);if(d.fm==='snapshot'){await api('finance/snapshot','POST');await fmLoad();notice('Balance snapshot saved.');return}if(!d.fm.endsWith('-delete')||!window.confirm('Remove this planning record? Financial transactions will not be deleted.'))return;const path=d.fm==='budget-delete'?'budget?category='+encodeURIComponent(r.budgets[i].category):d.fm==='recurring-delete'?'recurring/'+r.recurring[i].id:'rule/'+r.rules[i].id;await api('finance/'+path,'DELETE');await fmLoad();notice('Planning record removed.')}catch(err){notice(err.message)}});
