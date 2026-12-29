'use strict';
const Dashboard=(()=>{
  const titles={balances:'Account balances',plan:'Paycheck plan',review:'Needs review',safe:'Safe to Spend',watch:'Watchlist',due:'Upcoming bills & payments',recent:'Recent transactions',flow:'Cash flow forecast',pie:'Spending by category',calendar:'Recurring transactions',worth:'Net worth history'};
  const layoutKey=()=>phoneLayout.matches?'phone':'desktop';
  const key=k=>'folio.dashboard.'+(state.live?'live':state.sandbox?'sandbox':state.demo?'demo':'local')+'.'+k;
  function read(k,fallback){
    try{return JSON.parse(localStorage.getItem(key(k)))??fallback}catch{return fallback}
  }
  function save(k,v){
    try{localStorage.setItem(key(k),JSON.stringify(v))}
    catch{throw Error('Enable browser storage to save these preferences.')}
  }
  function layout(){
    const list=read(layoutKey(),[]);
    const ids=Object.keys(titles);
    const saved=Array.isArray(list)?list.filter(x=>ids.includes(x?.id)):[];
    return [...saved,...ids.filter(id=>!saved.some(x=>x.id===id)).map(id=>({id}))];
  }
  function arrange(){
    if(!$('homeGrid'))return;
    layout().forEach(({id,hide},i)=>{
      const el=document.querySelector('[data-widget="'+id+'"]');
      if(el){el.style.order=i;el.classList.toggle('offstage',!!hide)}
    });
    $('worthJump').hidden=document.querySelector('[data-widget="worth"]').classList.contains('offstage');
  }
  function controls(i,n){
    return '<div class="move">'+['↑','↓'].map((x,j)=>'<button type="button" class="secondary" aria-label="Move '+(j?'down':'up')+'" data-step="'+(j?1:-1)+'" '+(i===(j?n-1:0)?'disabled':'')+'>'+x+'</button>').join('')+'</div>';
  }
  function reorder(root,list,draw){
    [...root.children].forEach((row,i)=>row.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>{
      const j=i+Number(b.dataset.step);
      list.splice(j,0,...list.splice(i,1));draw();
      root.children[j].scrollIntoView({block:'nearest'});
    }));
  }
  function customize(){
    const k=layoutKey();
    let list=layout();
    modal('Customize Home','<p>Show and reorder widgets for this '+k+' layout. The summary stays at the top.</p><div id="layoutRows"></div><button type="button" class="ghost" id="defaults">Restore default layout</button>',()=>save(k,list));
    const root=$('layoutRows');
    function draw(){
      root.innerHTML=list.map(({id,hide},i)=>'<div class="line"><label><input type="checkbox" '+(hide?'':'checked')+'>'+titles[id]+'</label>'+controls(i,list.length)+'</div>').join('');
      root.querySelectorAll('input').forEach((b,i)=>b.onchange=()=>list[i].hide=!b.checked);
      reorder(root,list,draw);
    }
    $('defaults').onclick=()=>{list=Object.keys(titles).map(id=>({id}));draw()};
    draw();
  }
  const heading=(title,id,label)=>'<div class="dash-heading"><h2>'+title+'</h2><button id="'+id+'" class="ghost">'+label+'</button></div>';
  function recent(){
    return '<section class="panel" data-widget="recent">'+heading('Recent transactions','viewPeriod','View all')+
      state.transactions.map(t=>'<button class="dash-tx" data-edit="'+t.id+'">'+merchantBadge(t.merchant)+'<span>'+esc(t.merchant)+'<small>'+overviewDate(t.reporting_date)+(t.ignored?' · Excluded':'')+'</small></span><strong class="'+(t.ignored?'muted':t.amount>0?'positive':'')+'">'+(t.amount>0?'+':'')+money(t.amount)+'</strong></button>').join('')+
      (state.transactions.length?'':'<p>No transactions in this period.</p>')+'</section>';
  }
  function html(){
    return '<div id="homeGrid">'+WorkspaceUI.dashboard()+
      '<div id="flowHome"><div class="panel" data-widget="safe">Loading cash flow…</div></div>'+
      '<section class="panel" data-widget="watch">'+heading('My watchlist','editPins','Edit')+'<small>This month · compared with last month to date</small><div id="pins"></div><div id="pinDetail" hidden tabindex="-1"></div></section>'+
      '<section class="panel" data-widget="due">'+heading('Upcoming bills & payments','dueCalendar','Calendar')+'<div id="dueList">Loading bills…</div></section>'+recent();
  }
  function due(data){
    const root=$('dueList');
    if(!root)return;
    root.parentNode.querySelector('.match-note')?.remove();
    root.innerHTML=data.upcoming.map(e=>{
      const days=(Date.parse(e.date)-Date.parse(data.today))/86400000;
      const plan=e.source==='plan';
      const label=plan?'Plan · '+overviewDate(e.date):days<0?-days+'d overdue':days===0?'Today':days===1?'Tomorrow':'In '+days+' days';
      return '<button data-go="'+(plan?'Planning':e.source==='bill'?'Bills':'Recurring')+'">'+merchantBadge(e.name)+'<span>'+esc(e.name)+'</span><strong>'+money(-e.amount)+'</strong><small class="'+(days<0&&!plan?'negative':'')+'">'+label+'</small><small>'+(e.autopay?'Autopay · ':'')+(e.possible?'Possible match':plan?(e.estimated?'Estimate':'Planned'):overviewDate(e.date))+'</small></button>';
    }).join('')||'<p>No upcoming payments in the next 60 days.</p>';
    if(data.upcoming.some(e=>e.possible))root.insertAdjacentHTML('afterend','<small class="match-note">Possible matches are still unpaid in Folio. Verify before paying.</small>');
  }
  const same=(x,y)=>x.kind===y.kind&&x.name===y.name;
  function edit(list){
    const pins=list.map(x=>({...x}));
    modal('Edit watchlist','<p>Set optional monthly limits in dollars. Pins are saved in this browser.</p><div id="pinRows"></div><label>Track<select id="pinType"><option value="category">Category</option><option value="merchant">Merchant</option></select></label><input type="search" id="findPin" aria-label="Find item" placeholder="Find a category"><select id="choices" aria-label="Available items"></select><button type="button" class="secondary" id="addPin">+ Add to watchlist</button>',()=>save('pins',pins));
    const root=$('pinRows');
    function draw(){
      root.innerHTML=pins.map((x,i)=>'<div><div class="line"><strong>'+esc(x.name)+'</strong>'+controls(i,pins.length)+'</div><div class="line"><input type="number" min=".01" max="1000000000" step=".01" aria-label="Monthly limit for '+esc(x.name)+'" placeholder="No limit" value="'+(x.limit?x.limit/100:'')+'"><button type="button" class="ghost">Remove</button></div></div>').join('');
      root.querySelectorAll('input').forEach((b,i)=>b.oninput=()=>pins[i].limit=b.value?cents(b.value):0);
      root.querySelectorAll('.ghost').forEach((b,i)=>b.onclick=()=>{pins.splice(i,1);draw()});
      reorder(root,pins,draw);
    }
    let serial=0,timer;
    const type=$('pinType'),q=$('findPin'),choices=$('choices'),add=$('addPin');
    async function search(){
      const n=++serial;
      add.disabled=true;choices.replaceChildren();
      try{
        const values=type.value==='merchant'?await api('workspace/merchants?q='+encodeURIComponent(q.value)):state.labels.categories.filter(x=>x.toLowerCase().includes(q.value.toLowerCase()));
        if(n!==serial)return;
        values.forEach(x=>choices.add(new Option(x,x)));
        add.disabled=!values.length;
        if(!values.length)choices.add(new Option('No matches',''));
      }catch{choices.add(new Option('Search unavailable',''))}
    }
    type.onchange=()=>{q.value='';q.placeholder='Find a '+type.value;search()};
    q.oninput=()=>{serial++;add.disabled=true;clearTimeout(timer);timer=setTimeout(search,180)};
    add.onclick=()=>{
      const x={kind:type.value,name:choices.value};
      if(!pins.some(y=>same(x,y))){pins.push(x);draw();root.lastElementChild.scrollIntoView({block:'nearest'})}
    };
    draw();search();
  }
  async function watch(){
    const root=$('pins'),button=$('editPins'),box=$('pinDetail');
    if(!root)return;
    box.replaceChildren();box.hidden=true;button.disabled=true;
    if(FolioPrivacy.active()){root.textContent='Watchlist hidden while Scramble is on.';return}
    const end=today(),start=end.slice(0,8)+'01';
    try{
      const rows=await api('workspace/watch?as_of='+end);
      if(!root.isConnected||FolioPrivacy.active())return;
      const list=read('pins',rows.filter(r=>r.kind==='category'&&r.total).slice(0,4).map(({kind,name})=>({kind,name})));
      button.disabled=false;button.onclick=()=>edit(list);
      root.innerHTML=list.map(x=>{
        const {total,prior}=rows.find(r=>same(x,r))||{total:0,prior:0};
        const change=prior?Math.round((total/prior-1)*100):null;
        const note=change===null?(total?'New this month':'No spending'):change===0?'No change':(change>0?'↑ ':'↓ ')+Math.abs(change)+'%';
        return '<button>'+(x.kind==='category'?'<i>'+FolioPolish.categoryIcon(x.name)+'</i>':merchantBadge(x.name))+'<span>'+esc(x.name)+'</span><strong>'+money(total)+'</strong><small>'+note+'</small>'+
          (x.limit?'<progress aria-label="Monthly spending" max="'+x.limit+'" value="'+Math.min(total,x.limit)+'"></progress><small class="'+(total>x.limit?'negative':'')+'">'+money(Math.abs(x.limit-total))+(total>x.limit?' over':' left')+'</small>':'')+'</button>';
      }).join('')||'<p>Choose Edit to pin a merchant or category.</p>';
      let request=0;
      async function detail(x,offset=0){
        const n=++request;
        box.hidden=false;box.textContent='Loading…';
        try{
          const r=await api('workspace/breakdown?'+new URLSearchParams({metric:'expense',start,end,offset,[x.kind]:x.name}));
          if(n!==request||!box.isConnected||FolioPrivacy.active())return;
          box.innerHTML='<div class="line"><b>'+esc(x.name)+'</b><button class="ghost">Close</button></div>'+
            (r.entries.map(t=>'<div class="line"><span>'+esc(t.merchant)+'<small>'+overviewDate(t.reporting_date)+' · '+esc(t.category)+'</small></span>'+money(-t.amount)+'</div>').join('')||'No included spending.')+
            '<div class="toolbar">'+(offset?'<button data-offset="-25">Previous</button>':'')+(r.more?'<button data-offset="25">Next</button>':'')+'</div>';
          box.querySelector('button').onclick=()=>box.hidden=true;
          box.querySelectorAll('[data-offset]').forEach(b=>b.onclick=()=>detail(x,offset+Number(b.dataset.offset)));
          box.focus();
        }catch{box.textContent='Unable to load spending.'}
      }
      root.querySelectorAll('button').forEach((b,i)=>b.onclick=()=>detail(list[i]));
    }catch{root.textContent='Watchlist unavailable. Refresh to retry.'}
  }
  function attach(){
    if(!$('homeGrid'))return;
    arrange();watch();
    $('customHome').onclick=customize;
    $('dueCalendar').onclick=()=>{navigate('Bills');window.scrollTo(0,0)};
    $('viewPeriod').onclick=()=>{
      const {start,end}=state.summary;
      readDrillFilters('?'+new URLSearchParams({start,end}));
      txTransfers=true;navigate('Transactions');window.scrollTo(0,0);
    };
  }
  return {attach,arrange,html,due,watch};
})();

// Only intercept deliberate vertical pulls starting at the top of Home.
(()=>{
  let origin,armed=false,pulling=false,pending=false,timer;
  const chip=document.createElement('div');
  chip.id='pullNotice';chip.hidden=true;chip.setAttribute('role','status');
  document.body.append(chip);
  function show(text){
    clearTimeout(timer);chip.textContent=text;chip.hidden=false;
  }
  function clear(){origin=null;armed=pulling=false;if(!pending)chip.hidden=true}
  function available(){
    return document.body.classList.contains('folio-home')&&scrollY<=0&&!syncBusy&&!pending&&
      !FolioPrivacy.active()&&!document.querySelector('dialog[open],#mobileMore:popover-open');
  }
  document.addEventListener('touchstart',e=>{
    if(pending)return;
    clear();
    if(!available()||e.touches.length!==1||e.target.closest('aside,input,select,textarea,dialog,.account-scroll,#dueList'))return;
    const t=e.touches[0];origin=[t.clientX,t.clientY];
  },{passive:true});
  document.addEventListener('touchmove',e=>{
    if(!origin)return;
    if(!available()||e.touches.length!==1)return clear();
    const dx=Math.abs(e.touches[0].clientX-origin[0]),dy=e.touches[0].clientY-origin[1];
    if(dy<0||dx>Math.max(8,dy*.75))return clear();
    if(dy<6&&!pulling)return;
    if(e.cancelable)e.preventDefault();
    pulling=true;armed=dy>=86;
    show(armed?(state.plaid.configured&&state.plaid.items?.length?'Release to sync accounts':'Release to refresh'):'↓ Pull to refresh');
  },{passive:false});
  document.addEventListener('touchcancel',clear);
  document.addEventListener('touchend',async()=>{
    const run=armed&&available();clear();
    if(!run)return;
    pending=true;
    const bank=state.plaid.configured&&state.plaid.items?.length;
    show(bank?'Syncing accounts…':'Refreshing…');chip.classList.add('busy');
    try{
      if(bank){await manualSync();show($('notice').textContent||'Check sync status in Settings.')}
      else{await refresh();show('Refreshed · No connected banks')}
    }catch{show('Refresh failed. Try again.')}
    finally{pending=false;chip.classList.remove('busy');timer=setTimeout(clear,3500)}
  });
})();
