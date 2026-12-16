'use strict';
const WorkspaceUI = (() => {
  const stages = ['Paycheck','Obligations','Card funding','Review','Close','Goals & debt','History'];
  const paymentViews = ['Review inbox','Payments','Connections','History'];
  let stage = 0, paymentView = 0, period = '';

  function sectionPicker(root, labels, selected, groups, change) {
    const bar = document.createElement('div');
    bar.className = 'view-picker';
    bar.setAttribute('role','group');
    bar.setAttribute('aria-label','Workspace sections');
    const panels = [...root.querySelectorAll(':scope > .panel')];
    function select(index) {
      for (const child of bar.children) child.setAttribute('aria-pressed',String(child.value === String(index)));
      for (const panel of panels) {
        const title = panel.querySelector('h2')?.textContent;
        panel.hidden = index !== -1 && !!groups[title] && !groups[title].includes(index);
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
    root.prepend(bar);
    select(selected);
  }

  function planning(root,data) {
    if (!data) return;
    if (period !== data.period.start) {
      period = data.period.start;
      stage = data.period.closed ? 3 : 0;
    }
    const summary = root.querySelector(':scope > .cards');
    if (summary) summary.classList.add('plan-summary');
    sectionPicker(root, stages, stage, {
      'Paycheck candidates':[0], 'To Bills / To Other':[1], 'Debit budget':[1],
      'Credit card reconciliation':[2], 'Reimbursements':[2],
      'Funding totals':[2,3,4], 'Recommended transfers and card payments':[3,4],
      'Account snapshot & projections':[3,4], 'Savings goals':[5], 'Debt payoff estimates':[5],
      'ODS workbook history':[6], 'Historical allocation averages':[6], 'Planning audit':[6]
    }, value => {
      stage = value;
      const close = root.querySelector('[data-plan="close"]');
      if (close) close.hidden = ![-1,4].includes(stage);
    });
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
  function dashboard() {
    const {start,end,uncategorized} = state.summary;
    const due = state.bills.filter(b=>!b.paid && b.due <= today());
    const params = new URLSearchParams({category:'Uncategorized',start,end});
    return `<div class="overview-layout beta-overview">
      ${panel('Net worth history','<div id="worthHistory" role="status">Loading history…</div>')}
      ${panel('Paycheck plan','<div id="currentPlan" role="status">Loading plan…</div><button data-go="Planning">Open planning</button>')}
      </div><div class="review-strip"><strong>Needs review</strong>
      <a data-drill="1" href="${routes.Transactions}?${params}">${uncategorized} uncategorized in period</a>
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
      if (history.isConnected) history.innerHTML = trend(data.snapshots);
    }).catch(()=>{history.textContent='History unavailable.';});
    loadPlan();
  }

  function accounts() {
    const groups = new Map();
    for (const a of state.accounts) {
      if (!groups.has(a.kind)) groups.set(a.kind,[]);
      groups.get(a.kind).push(a);
    }
    return [...groups].map(([kind,items])=>{
      const title = ({cash:'Cash',credit:'Credit cards',loan:'Loans',asset:'Assets',liability:'Liabilities'})[kind] || kind;
      return `<details class="account-group" open><summary>${esc(title)} · ${items.length}</summary>
        <div class="accountgrid">${items.map(a=>panel(esc(a.name),
          `<small>${esc(a.institution||'Manual')}</small><span class="big ${a.balance<0?'negative':''}">${money(a.balance)}</span>
          ${a.external_key?.startsWith('plaid:')?'<small>Synced with Plaid</small>':'<button class="secondary" data-account="'+a.id+'">Edit balance</button>'}
          <button class="ghost" data-account-register="${a.id}">Transactions →</button>`)).join('')}</div></details>`;
    }).join('') || '<p>No accounts yet.</p>';
  }
  return {dashboard,attach,planning,payments,accounts,trend};
})();
