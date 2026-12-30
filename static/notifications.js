'use strict';
const Notifications=(()=>{
  const bell=document.getElementById('alertBell'),box=document.getElementById('inbox');
  const types={
    balance:['Low balance','M3 6h18v13H3zM3 10h18M7 15h3'],
    connection:['Account connection','M12 3L2 20h20L12 3Zm0 6v4m0 3v.2'],
    duplicate:['Possible duplicate','M8 8h12v13H8zM4 16V3h11'],
    bill:['Upcoming payments','M4 5h16v16H4zM8 3v4m8-4v4M4 11h16m-12 5h4'],
    budget:['Budget progress','M4 20V12h3v8zm7 0V4h3v16zm7 0V9h3v11z'],
    price:['Subscription price increase','M3 17l7-7 4 4 7-9m-7 0h7v7'],
    paycheck:['Paycheck deposits','M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5']
  };
  let fetching=false,data,view='Inbox',busy=false,serial=0,failed=false;
  const active=()=>data.items.filter(a=>a.status!=='dismiss');
  const unread=()=>data?active().filter(a=>a.status==='new'):[];
  function badge(){
    const n=unread().length,b=bell.querySelector('b');
    b.hidden=!n;b.textContent=n>99?'99+':String(n);
    bell.setAttribute('aria-label',n?'Notifications, '+n+' unread':'Notifications');
  }
  async function reload(reuse=false){
    if(reuse&&fetching)return;
    const id=++serial;
    fetching=false;
    if(FolioPrivacy.active()){
      data=null;bell.disabled=true;badge();box.close();box.replaceChildren();return;
    }
    bell.disabled=false;
    if(busy)return;
    try{
      fetching=true;
      const result=await api('alerts?as_of='+today());
      if(id!==serial||FolioPrivacy.active()||busy)return;
      failed=false;data=result;
    }catch{
      if(id!==serial)return;
      failed=true;data=null;
    }finally{if(id===serial)fetching=false}
    badge();
    if(box.open&&view!=="Settings"){
      const focused=document.activeElement;
      const action=focused?.dataset.act, key=focused?.closest("[data-key]")?.dataset.key;
      draw();
      if(action){const next=[...box.querySelectorAll("[data-act]")].find(b=>b.dataset.act===action&&b.dataset.view===focused.dataset.view&&b.closest("[data-key]")?.dataset.key===key);next?.focus({preventScroll:true})}
    }
  }
  function copy(a){
    const date=a.day?overviewDate(a.day):'';
    switch(a.kind){
      case 'connection':return ['Sync needs attention',a.name+' couldn’t refresh. Check the connection.'];
      case 'balance':return ['Below minimum '+(a.day===today()?'today':'on '+date),a.name+' · Low of '+money(a.amount)+' against a '+money(a.minimum)+' minimum.'];
      case 'bill':return [a.name+(a.days===0?' due today':a.days===1?' due tomorrow':' due in '+a.days+' days'),money(a.amount)+' · '+date];
      case 'price':return [a.name+' price increased',money(a.old)+' → '+money(a.amount)+' · '+date];
      case 'budget':return [a.name+' · '+a.percent+'% used',money(a.amount)+' of '+money(a.limit)+' this month.'];
      case 'paycheck':return [a.confirmed?'Paycheck received':'Possible paycheck',a.name+' · +'+money(a.amount)+' · '+date];
      case 'duplicate':return ['Possible duplicate',a.name+' · '+money(a.amount)+' twice within a day.'];
    }
  }
  function row(a){
    const [title,detail]=copy(a),hidden=a.status==='dismiss';
    return `<div class="alertRow ${a.status}" data-key="${a.key}">
      <button data-act="open"><span class="alertIcon ${a.kind}">${homeIcon(types[a.kind][1])}</span>
      <span><strong>${esc(title)}</strong><small>${esc(detail)}</small></span></button>
      <button data-act="${hidden?'restore':'dismiss'}" aria-label="${hidden?'Restore':'Dismiss'} ${esc(title)}">${hidden?'↶':'×'}</button></div>`;
  }
  function settings(){
    const p=data.settings;
    const choice=(k,title,opts,unit)=>select(k,title,String(p[k]),opts.map(v=>[String(v),v+(k==='lead'&&v===1?' day ahead':unit)]));
    return `<div id="pushDevice"></div><form id="alertPrefs"><h3>Alert types</h3><div class="alertGroup">
      ${Object.entries(types).map(([id,[name,icon]])=>`<label><span class="alertIcon ${id}">${homeIcon(icon)}</span>${name}<input type="checkbox" role="switch" name="${id}" ${p.muted.includes(id)?'':'checked'}></label>`).join('')}</div>
      <h3>When to alert me</h3>
      ${choice('lead','Payment reminder',[1,3,7],' days ahead')}
      ${choice('threshold','Monthly budget used',[75,80,90,100],'%')}
      ${choice('horizon','Balance forecast window',[7,14,30,60],' days')}
      <small>Set each account’s minimum in Cash Flow Forecast. These preferences apply to this Folio workspace.</small>
      <button type="submit">Save preferences</button></form>`;
  }
  function draw(){
    const prefs=view==='Settings',n=unread().length;
    let content='';
    if(!data)content=failed?'<p>Alerts unavailable.</p><button data-act="retry">Try again</button>':'Checking for alerts…';
    else if(prefs)content=settings();
    else{
      const items=view==='Dismissed'?data.items.filter(a=>a.status==='dismiss'):view==='Unread'?unread():active();
      content=`<div class="inboxTools"><b>${n} unread</b><button data-act="read" ${n?'':'disabled'}>Mark all as read</button></div>
        <div class="renewTabs">${['Inbox','Unread','Dismissed'].map(x=>`<button data-act="tab" data-view="${x}" aria-pressed="${x===view}">${x}</button>`).join('')}</div>`;
      for(const [title,test] of [['Needs attention',a=>a.priority===0||a.kind==='duplicate'],['Coming up',a=>a.kind==='bill'],['Recent updates',a=>a.priority>1]]){
        const rows=items.filter(test);
        if(rows.length)content+='<h3>'+title+'</h3><div class="alertGroup">'+rows.map(row).join('')+'</div>';
      }
      if(!items.length)content+='<p class="empty">'+(view==='Inbox'?'You’re all caught up.':'No '+view.toLowerCase()+' alerts.')+'</p>';
    }
    box.innerHTML=`<div class="inboxHead"><button aria-label="${prefs?'Back':'Alert settings'}" data-act="${prefs?'back':'settings'}" ${data?'':'disabled'}>${homeIcon(prefs?'M20 12H4m7 7-7-7 7-7':'M3 7h6m4 0h8M3 17h10m4 0h4M9 5h4v4H9zm4 10h4v4h-4z')}</button><h2 id="inboxTitle">${prefs?'Alert settings':'Notifications'}</h2><button data-act="close" aria-label="Close">×</button></div><div id="alertError" role="alert"></div>${content}`;
    if(prefs)FolioPush.attach();
  }
  function jump(a){
    if(a.kind==='duplicate'){
      txAccount=String(a.account);txQuery=a.name;txCategory=txStart=txEnd='';txPage=1;
      txExcluded='all';txTransfers=true;txSpending=false;navigate('Transactions');return;
    }
    if(a.kind==='budget')fmMonth=today().slice(0,7);
    if(a.kind==='price'||a.kind==='bill')recurringView=a.kind==='price'?'Subscriptions':'Upcoming';
    const target={budget:'Budgets',price:'Recurring',paycheck:'Planning',connection:'Accounts',
      balance:'Accounts',bill:a.source==='plan'?'Planning':a.source==='bill'?'Bills':'Recurring'}[a.kind];
    navigate(target);window.scrollTo(0,0);
  }
  async function write(fn){
    if(busy)return;
    busy=true;serial++;box.setAttribute('aria-busy','true');
    try{await fn();badge();if(box.open)draw()}
    catch(e){if(box.open)$('alertError').textContent=e.message}
    finally{busy=false;box.removeAttribute('aria-busy')}
  }
  box.onsubmit=e=>{
    e.preventDefault();
    const f=e.target.elements;
    const settings={muted:Object.keys(types).filter(k=>!f[k].checked),lead:+f.lead.value,threshold:+f.threshold.value,horizon:+f.horizon.value};
    write(async()=>{
      await api('alerts/settings','PUT',settings);
      const next=await api('alerts?as_of='+today());
      if(!FolioPrivacy.active()){data=next;view='Inbox';box.scrollTop=0}
    });
  };
  box.onclick=e=>{
    const b=e.target.closest('button[data-act]');
    if(!b)return;
    const act=b.dataset.act;
    if(act==='close')return box.close();
    if(busy)return;
    if(act==='retry')return reload();
    if(['tab','settings','back'].includes(act)){
      view=b.dataset.view||(act==='settings'?'Settings':'Inbox');draw();box.scrollTop=0;box.querySelector(act==="tab"?"[aria-pressed=true]":".inboxHead button")?.focus({preventScroll:true});return;
    }
    const a=data.items.find(i=>i.key===b.closest('[data-key]')?.dataset.key);
    const targets=a?[a]:unread();
    write(async()=>{
      const action=act==='open'?'read':act;
      if(act!=='open'||a.status==='new'){
        await api('alerts/state','POST',{action,keys:targets.map(t=>t.key)});
        targets.forEach(t=>t.status=action==='restore'?'new':action);
      }
      if(act==='open'&&box.open){box.close();jump(a)}
    });
  };
  bell.onclick=()=>{view='Inbox';draw();box.showModal();box.scrollTop=0;reload(true)};
  box.onclose=()=>box.replaceChildren();
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&data)reload()});
  return {reload};
})();
