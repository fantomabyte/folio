'use strict';
const WorkspaceUI = (() => {
  const stages = ['Paycheck','Obligations','Card funding','Review','Payments & Transfers','Close','Goals & debt','History'];
  const paymentViews = ['Review inbox','Payments','Connections','Logs'];
  let stage = 0, paymentView = 0, period = '';

  function sectionPicker(root, labels, selected, groups, change) {
    const bar = document.createElement('div');
    bar.className = 'view-picker';
    bar.setAttribute('role','group');
    bar.setAttribute('aria-label','Workspace sections');
    const panels = [...root.querySelectorAll(':scope > .panel')];
    function select(index) {
      for (const child of buttons) child.setAttribute('aria-pressed',String(child.value === String(index)));
      for (const panel of panels) {
        const title = panel.querySelector('h2')?.textContent;
        panel.hidden = title==="Bill synchronization history" ? index!==3 : index !== -1 && !!groups[title] && !groups[title].includes(index);
      }
      change(index);
    }
    [...labels,'All sections'].forEach((label,i) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'secondary';
      button.textContent = label;
      button.value = i === labels.length ? -1 : i;
      button.onclick = () => select(Number(button.value));
      bar.append(button);
    });
    const buttons = [...bar.children];
    root.prepend(bar);
    select(selected);
  }

  function planning(root,data) {
    if (!data) return;
    if (period !== data.period.start) {
      period = data.period.start;
      stage = data.period.closed ? 3 : 0;
    }
    const totals = data.totals;
    const entries = [
      ['Planned items', totals.planned, 'var(--accent)'],
      ['Debit-funded charges', totals.debit_allocated, 'var(--focus)'],
      ['Posted debit spending', totals.direct_spending, 'var(--muted)'],
      ['Remaining', totals.remaining, 'var(--track)']
    ];
    const summary = root.querySelector(':scope > .cards');
    summary.className = 'panel paycheck-summary';
    const showBar = !FolioPrivacy.active() && totals.paycheck > 0 && entries.every(([,value])=>value>=0);
    const bar = showBar ? `<div class="paycheck-bar" aria-hidden="true">${entries.map(([,value,color])=>
      `<i style="flex:${value};background:${color}"></i>`).join('')}</div>` : '';
    summary.innerHTML = `<h2>Paycheck plan</h2>
      <small>${esc($('planPeriod').selectedOptions[0].textContent)}</small>
      <div class="big ${totals.remaining<0?'negative':'positive'}">${money(totals.remaining)}</div>
      <p>Remaining of ${money(totals.paycheck)}</p>${bar}
      ${entries.slice(0,3).map(([label,value,color])=>line(`<i class="plan-dot" style="background:${color}"></i>${label}`,value)).join('')}
      ${line('Total allocated',totals.planned+totals.debit_allocated+totals.direct_spending)}
      <details><summary>Card reconciliation</summary>${line('Selected charges',totals.card_charges)}
      <small>Net selected charges, separate from the statement balance.</small></details>`;
    const actions = document.createElement('div');
    actions.className = 'plan-actions';
    const back = document.createElement('button');
    const next = document.createElement('button');
    back.className = 'secondary';
    back.textContent = 'Back';
    next.textContent = 'Continue →';
    actions.append(back,next);

    sectionPicker(root, stages, stage, {
      'Paycheck candidates':[0], 'To Bills / To Other':[1], 'Debit budget':[1],
      'Credit card reconciliation':[2], 'Reimbursements':[2],
      'Funding totals':[2,3,5], 'Payments & Transfers':[4], 'Recommended transfers and card payments':[3,5],
      'Account snapshot & projections':[3,5], 'Savings goals':[6], 'Debt payoff estimates':[6],
      'ODS workbook history':[7], 'Historical allocation averages':[7], 'Planning audit':[7]
    }, value => {
      stage = value;
      const close = root.querySelector('[data-plan="close"]');
      if (close) close.hidden = ![-1,5].includes(stage);
    });
    const picker = root.querySelector('.view-picker');
    const tools = root.querySelector('.panel');
    const steps = document.createElement('div');
    steps.className = 'paycheck-steps';
    for (const [index,button] of [...picker.children].slice(0,6).entries()) {
      button.textContent = (index+1)+'. '+button.textContent;
      steps.append(button);
    }
    const body = document.createElement('div');
    body.className = 'plan-body stack';
    const grid = document.createElement('div');
    grid.className = 'plan-grid';
    for (const panel of [...root.children]) {
      if (![tools,picker,summary].includes(panel)) body.append(panel);
    }
    body.append(actions);
    grid.append(body,summary);
    root.replaceChildren(steps,tools,grid,picker);
    const details = document.createElement('details');
    details.innerHTML = '<summary>Period options & guide</summary>';
    const toolbar = tools.querySelector('.toolbar');
    const periodSelect = toolbar.querySelector('label');
    for (const child of [...tools.children]) {
      if (child !== toolbar && child.tagName !== 'H2') details.append(child);
    }
    tools.querySelector('h2').remove();
    tools.classList.add('period-controls');
    tools.prepend(periodSelect);
    tools.append(details);
    const status = body.querySelector('.panel');
    const update = () => {
      actions.hidden = stage < 0 || stage > 5;
      back.hidden = stage === 0;
      next.hidden = stage === 5;
      status.hidden = stage !== -1 && stage !== 5 && !data.issues.length && !data.warnings.length && !data.period.closed;
      if (stage === 0 && status.hidden) {
        status.hidden = false;
      }
    };
    for (const group of [steps,picker]) {
      group.addEventListener('click',update);
    }
    function move(offset) {
      const target = steps.children[stage+offset];
      target.click();
      target.focus();
      steps.scrollIntoView({block:'start'});
    }
    back.onclick = () => move(-1);
    next.onclick = () => move(1);
    update();

  }

  function payments(root) {
    const periodField = root.querySelector('#biPeriod')?.closest('label');
    if (periodField) root.prepend(periodField);
    const status = root.querySelector('#biNotice');
    if (status) root.prepend(status);
    sectionPicker(root,paymentViews,paymentView,{
      'Upcoming plan items':[0,1], 'Bill evidence and review':[0], 'Payment center':[1],
      'Bill sources':[2], 'Sender mappings':[2], 'Loan mappings':[2],
      'Bill synchronization history':[3]
    }, value => { paymentView = value; });
  }

  function trend(rows) {
    if (FolioPrivacy.active()) return '<p>History hidden while Scramble is on.</p>';
    if (rows.length < 2) return '<p>Trend available after two daily snapshots.</p>';
    const values = rows.map(r => r.total);
    const low = Math.min(...values), high = Math.max(...values);
    const first = rows[0], last = rows.at(-1);
    const span = Date.parse(last.day)-Date.parse(first.day);
    const points = rows.map(r => {
      const x = (Date.parse(r.day)-Date.parse(first.day))*600/span;
      const y = high === low ? 72 : 136-128*(r.total-low)/(high-low);
      return x+','+y;
    });
    const delta = last.total-first.total;
    return `<strong class="${delta<0?'negative':'positive'}">${delta>0?'+':''}${money(delta)} change</strong>
      <svg class="worth-chart" viewBox="0 0 600 148" role="img" aria-label="Net worth from ${money(first.total)} to ${money(last.total)}">
      <path d="M0 8H600M0 72H600M0 136H600" stroke="var(--line)" stroke-dasharray="4 5"/>
      <polygon points="0,148 ${points.join(' ')} 600,148" fill="currentColor" opacity=".09"/>
      <polyline points="${points.join(' ')}" stroke="currentColor" fill="none" stroke-linejoin="round" stroke-width="3"/></svg>
      <div class="line"><small>${esc(dateDisplay(first.day))}</small><small>${esc(dateDisplay(last.day))}</small></div>
      <details><summary>Daily balances</summary><div class="account-scroll">${rows.slice().reverse().map(r=>line(esc(dateDisplay(r.day)),r.total)).join('')}</div></details>`;
  }
  function line(label,value) {
    return `<div class="line"><span>${label}</span><strong>${money(value)}</strong></div>`;
  }
  const expandedBalances=new Set();
  const labels={checking:'Checking',savings:'Savings',credit:'Credit cards',
    investment:'Investments',asset:'Assets',liability:'Liabilities'};
  function accountGroup(a){
    if(a.kind!=='cash')return a.kind;
    const type=a.deposit_type||String(a.name).match(/\b(checking|savings)\b/i)?.[1].toLowerCase();
    return type==='savings'?'savings':'checking';
  }
  function groupIcon(key){
    const path={
      checking:'M2 9l10-6 10 6H2zm4 3v6m6-6v6m6-6v6M3 21h18',
      savings:'M4 10Q6 5 14 6l4-3v5l3 2v5l-3 1-1 4h-3l-1-2H9l-1 2H5l-1-6Q1 14 2 10m7-1h4m3 2v1',
      credit:'M3 5h18v14H3zM3 10h18M6 15h4',
      investment:'M4 20v-7h3v7zM11 20V8h3v12zM18 20V3h3v17z',
      asset:'M3 12l9-8 9 8m-16-1v9h14v-9M10 20v-6h4v6',
      liability:'M5 3h14v18H5zM9 8h6M9 12h6M9 16h3'
    };
    return `<i class="group-symbol"><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${path[key]}"/></svg></i>`;
  }
  function balanceGroups(accounts){
    const groups=new Map();
    for(const a of FolioCalendar.sortAccounts(accounts)){
      const key=accountGroup(a);
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push(a);
    }
    return Object.entries(labels).filter(([key])=>groups.has(key)).map(([key,label])=>{
      const items=groups.get(key);
      const total=items.reduce((n,a)=>n+a.balance,0);
      return `<details class="balance-group" data-kind="${key}" ${expandedBalances.has(key)?'open':''}>
        <summary>${groupIcon(key)}<span>${label} <small>(${items.length})</small></span>
          <strong class="${total<0?'negative':''}">${money(total)}</strong></summary>
        ${items.map(a=>`<div class="line"><div>${esc(a.name)}<small>${esc(a.institution||'Manual')}</small></div>
          <strong class="${a.balance<0?'negative':''}">${money(a.balance)}</strong></div>`).join('')}
      </details>`;
    }).join('')||'<p>No accounts yet.</p>';
  }
  function dashboard() {

    const due = state.bills.filter(b=>!b.paid && b.due <= today());
    return `
      <div data-widget="balances" class="panel balance-widget">
        <div class="balance-heading"><h2>Account balances</h2><div id="balanceSync"></div></div>
        <div class="account-scroll" role="region" aria-label="All account balances">${balanceGroups(state.accounts)}</div>
      </div>
      <div data-widget="plan">${panel('Paycheck plan','<div id="currentPlan" role="status">Loading plan…</div><button data-go="Planning">Open planning</button>')}
      </div><div class="review-strip" data-widget="review"><strong>Needs review</strong>

      <button class="ghost" data-go="Bills">${due.length} unpaid bills due through today</button>
      <button class="ghost" data-go="Payments">Bill inbox →</button></div>`;
  }
  async function loadPlan() {
    const root = $('currentPlan');
    try {
      const index = await api('planning');
      if (!root.isConnected) return;
      const current = index.periods.find(p=>!p.closed && p.start<=today() &&
        Date.parse(today())-Date.parse(p.start)<14*86400000);
      if (!current) {
        root.textContent = 'No open plan covers today.';
        return;
      }
      const data = await api('planning/period/'+current.start);
      if (!root.isConnected) return;
      const t = data.totals;
      root.innerHTML = `<small>Payday ${esc(dateDisplay(current.start))}</small>
        <div class="big ${t.remaining<0?'negative':'positive'}">${money(t.remaining)} remaining</div>
        ${line('Take-home pay',t.paycheck)}${line('Planned items',t.planned)}
        ${line('Debit-funded charges',t.debit_allocated)}${line('Posted debit spending',t.direct_spending)}
        <p>${data.issues.length} issues · ${data.warnings.length} warnings</p>`;
      root.nextElementSibling.onclick = () => FolioPlanning.choose(current.start);
    } catch {root.textContent = 'Plan unavailable. Open Planning for details.';}
  }
  function attach() {
    document.querySelectorAll('.balance-group').forEach(group=>{
      group.ontoggle=()=>{if(group.isConnected){
        if(group.open)expandedBalances.add(group.dataset.kind);
        else expandedBalances.delete(group.dataset.kind);
      }};
    });
    const history = $('worthHistory');
    const inbox = document.querySelector('.review-strip [data-go="Payments"]');
    if (inbox) inbox.onclick = () => { paymentView = 0; };
    if (!history) return;
    if (FolioPrivacy.active()) {
      history.textContent = 'History hidden while Scramble is on.';
      $('currentPlan').textContent = 'Plan hidden while Scramble is on.';
      return;
    }
    api('finance').then(data=>{
      if (history.isConnected){history.innerHTML = trend(data.snapshots);homeWorth(data.snapshots)}
    }).catch(()=>{history.textContent='History unavailable.';});
    loadPlan();
  }

  function accounts() {
    const groups = new Map();
    for (const a of state.accounts) {
      const key=accountGroup(a);
      if (!groups.has(key)) groups.set(key,[]);
      groups.get(key).push(a);
    }
    return [...groups].map(([kind,items])=>{
      const title = labels[kind] || kind;
      return `<details class="account-group" open><summary>${esc(title)} · ${items.length}</summary>
        <div class="accountgrid">${items.map(a=>panel(esc(a.name),
          `<small>${esc(a.institution||'Manual')}</small><span class="big ${a.balance<0?'negative':''}">${money(a.balance)}</span>
          ${a.external_key?.startsWith('plaid:')?'<small>Synced with Plaid</small>':'<button class="secondary" data-account="'+a.id+'">Edit balance</button>'}
          <button class="ghost" data-account-register="${a.id}">Transactions →</button>`)).join('')}</div></details>`;
    }).join('') || '<p>No accounts yet.</p>';
  }
  return {dashboard,attach,planning,payments,accounts,trend};
})();
