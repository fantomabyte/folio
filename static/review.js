'use strict';
const Review=(()=>{
  let session;
  const icons={
    skip:'M5 5l10 7-10 7zM19 5v14',
    edit:'M4 16L16 4l4 4-12 12H4zM13 7l4 4',
    approve:'M4 12l5 5L20 6',
    leave:'M20 12H4m7 7-7-7 7-7',
    undo:'M9 4L3 10l6 6M3 10h11a6 6 0 0 1 0 12h-3'
  };
  function swipe(el,choose){
    let start,dx=0;
    const reset=()=>{
      start=null;dx=0;el.style.transform='';
      el.classList.remove('dragging','approve','skip');
    };
    el.onpointerdown=e=>{
      if(!e.isPrimary||e.button!==0||e.target.closest('button,select,.review-picker')||el.closest('[aria-busy=true]'))return;
      start=[e.clientX,e.clientY];
      el.setPointerCapture(e.pointerId);
    };
    el.onpointermove=e=>{
      if(!start||!e.isPrimary)return;
      dx=e.clientX-start[0];
      if(Math.abs(e.clientY-start[1])>Math.abs(dx)+10)return reset();
      el.classList.add('dragging');
      el.style.transform='translate3d('+dx+'px,0,0) rotate('+dx/21+'deg)';
      el.classList.toggle('approve',dx>28);
      el.classList.toggle('skip',dx< -28);
    };
    el.onpointercancel=el.onlostpointercapture=()=>{if(start)reset()};
    el.onpointerup=e=>{
      if(!start||!e.isPrimary)return;
      const distance=dx;
      if(Math.abs(distance)<Math.min(96,el.clientWidth*.25))return reset();
      start=null;dx=0;el.classList.remove('dragging');
      choose(distance>0?'approve':'skip');
    };
  }
  function attach(){
    const room=$('reviewRoom');
    if(!room){session=null;return}
    const {start,end}=state.summary;
    const range=new URLSearchParams({start,end}).toString();
    if(session?.range!==range)session={range,skips:new Set(),history:[],focus:null,mode:'attention',done:new Set()};
    const s=session;
    room.innerHTML=`<div class="review-bar"><button id="leaveReview" aria-label="Return to Home">${homeIcon(icons.leave)}</button>
      <select aria-label="Review mode" id="reviewMode">
        <option value="attention">Needs attention</option><option value="unreviewed">Unreviewed</option><option value="all">All transactions</option>
      </select>
      <button id="undoReview" aria-label="Undo last swipe" disabled>${homeIcon(icons.undo)}</button></div>
      <small><b id="reviewCount" aria-live="polite"></b> · ${overviewDate(start)} – ${overviewDate(end)}</small>
      <div id="reviewStage" tabindex="-1">Loading transactions…</div>`;
    const stage=$('reviewStage'),undo=$('undoReview'),exit=$('leaveReview');
    const mode=$('reviewMode');
    mode.value=s.mode;
    mode.onchange=()=>{
      if(busy)return;
      session={range,skips:new Set(),history:[],focus:null,mode:mode.value,done:new Set()};
      attach();
    };
    exit.onclick=()=>{
      if(history.state?.review)history.back();
      else{history.replaceState({},'',routes.Overview);render()}
    };
    if(FolioPrivacy.active()){stage.textContent='Turn off Scramble to review transactions.';return}
    let queue=[],busy=false,signals;
    const active=()=>stage.isConnected&&!FolioPrivacy.active();
    function lock(value){
      busy=value;mode.disabled=value;
      room.setAttribute('aria-busy',String(value));
      undo.disabled=value||!s.history.length;
      exit.disabled=value;
      stage.querySelectorAll('button,select').forEach(b=>b.disabled=value);
    }
    function failed(e){
      if(!active())return;
      lock(false);
      stage.innerHTML='<p role="alert">'+esc(e.message)+'</p><button>Reload</button>';
      stage.querySelector('button').onclick=()=>refresh().catch(failed);
    }
    async function show(){
      if(!active())return;
      s.focus=queue[0]??null;
      $('reviewCount').textContent=queue.length?queue.length+' left':'Review complete';
      if(!queue.length){
        stage.innerHTML=`<div class="review-finish"><h2>${s.skips.size?'End of this pass':'All caught up'}</h2>
        ${s.skips.size?'<p>Skipped transactions keep their review status.</p><button id="again">Revisit skipped ('+s.skips.size+')</button>':`<p>${s.mode==='attention'?'Nothing flagged. Select Unreviewed to check the rest.':'No more transactions for this period.'}</p>`}
        <button class="secondary" id="reviewDone">Return home</button></div>`;
        $('reviewDone').onclick=exit.onclick;
        if($('again'))$('again').onclick=()=>{s.skips.clear();s.history=s.history.filter(a=>a.receipt);attach()};
        lock(false);return;
      }
      const t=await api('review/'+queue[0]+(s.mode==='all'?'?include_reviewed=true':''));
      if(!active())return;
      const parts=t.splits.length?t.splits:[t];
      const category=parts.map(p=>p.category).join(' · ');
      const excluded=parts.every(p=>p.ignored);
      const tone=excluded?'neutral':t.amount>0?'credit':'debit';
      const signal=signals.get(t.id);
      const tip=signal&&({
        duplicate:'Possible duplicate · Same amount here within one day.',
        high:'Unusual spend · Typical purchase here is '+money(signal.value)+'.',
        increase:'Possible monthly price increase from '+money(signal.value)+'.',
        usual:'Typical purchase here · '+money(signal.value)
      })[signal.kind];
      const info=t.split_stale?'The bank amount changed. Check the split.':
        tip|| (parts.some(p=>p.category==='Uncategorized')?'Choose a category or approve as uncategorized.':
        excluded?'Excluded from reporting totals.':t.note||'Swipe left to skip or right to approve.');
      stage.innerHTML=`<div class="review-deck ${queue.length>1?'stacked':''}">
        <article class="review-card ${tone}">
          <time>${overviewDate(t.reporting_date)}</time>
          <div class="review-core">${merchantBadge(t.merchant)}
            <h2><button id="cardMerchant">${esc(t.display_name||t.merchant)} ›</button></h2>
            <strong>${t.amount>0?'+':''}${money(t.amount)}</strong>
            ${t.splits.length
              ? `<button id="reviewCategory" title="${esc(category)}">Edit split · ${parts.length} allocations</button>`
              : `<div class="review-picker">
                  <span aria-hidden="true">${FolioPolish.categoryIcon(category)} <b>${esc(category)}</b> ⌄</span>
                  <select id="reviewCategory" aria-label="Transaction category">
                    ${[...new Set([...state.labels.categories,t.category])].sort().map(name=>
                      `<option ${name===t.category?'selected':''} value="${esc(name)}">${esc(name)}</option>`).join('')}
                  </select>
                </div>`}
          </div>
          <div class="review-meta">${esc(t.account_name)}${t.card_suffix?' •'+esc(t.card_suffix):''}
          ${t.posted!==t.reporting_date?'<small>Posted '+overviewDate(t.posted)+'</small>':''}</div>
          ${s.offer===t.id?'<button id="remember">Remember this category ›</button>':'<p>'+esc(t.reviewed?'Reviewed · '+info:info)+'</p>'}
        </article></div>
        <div class="review-actions">${[['skip','Skip'],['edit','Edit'],['approve',t.reviewed?'Next':'Approve']].map(([id,title])=>`<button id="review-${id}"><span>${homeIcon(icons[id])}</span>${title}</button>`).join('')}</div>`;
      const card=stage.querySelector('article');
      async function choose(action){
        if(busy||!active())return;
        lock(true);
        const right=action==='approve';
        card.classList.add(right?'approve':'skip');
        const motion=matchMedia('(prefers-reduced-motion: reduce)').matches?null:
          card.animate([{transform:card.style.transform||'none',opacity:1},{transform:'translateX('+(right?1:-1)*Math.max(500,innerWidth)+'px) rotate('+(right?14:-14)+'deg)',opacity:0}],{duration:220,easing:'ease-in',fill:'forwards'});
        try{
          const result=right&&!t.reviewed?await api('review/'+t.id,'POST',{version:t.version}):{};
          s.offer=null;
          if(right){
            s.done.add(t.id);
            if(!t.reviewed)state.summary.pending=Math.max(0,state.summary.pending-1);
          }
          else s.skips.add(t.id);
          s.history.push({id:t.id,receipt:result.receipt});
          queue.shift();
          await motion?.finished;
          await show();
        }catch(e){failed(e)}
      }
      $('cardMerchant').onclick=()=>merchantPage(t.id).catch(failed);
      if($('remember'))$('remember').onclick=()=>fmRuleEditor({merchant:t.merchant,category:t.category,direction:t.amount<0?'expense':'income'});
      const picker=$('reviewCategory');
      if(t.splits.length)picker.onclick=()=>splitEditor(t);
      else picker.onchange=async()=>{
        if(busy||!active()||picker.value===t.category)return;
        lock(true);
        try{
          await api('transactions/'+t.id+'/quick-label','PATCH',
            {field:'category',expected:t.category,value:picker.value});
          s.offer=picker.value==='Uncategorized'?null:t.id;
          // Reload the card version and totals before allowing approval.
          if(active())await refresh();
        }catch(e){failed(e)}
      };
      $('review-edit').onclick=()=>txEditor(t);
      $('review-skip').onclick=()=>choose('skip');
      $('review-approve').onclick=()=>choose('approve');
      swipe(card,choose);
      lock(false);
    }
    undo.onclick=async()=>{
      const last=s.history.at(-1);
      if(!last||busy)return;
      lock(true);
      try{
        if(last.receipt){
          await api('review/'+last.id,'POST',{undo:true,version:last.receipt});
          state.summary.pending++;
        }else s.skips.delete(last.id);
        s.done.delete(last.id);s.offer=null;s.history.pop();s.focus=last.id;
        if(active())attach();
      }catch(e){failed(e)}
    };
    lock(true);
    api('review?'+range+'&mode='+s.mode).then(items=>{
      if(!active())return;
      signals=new Map(items.map(item=>[item.id,item]));
      const ids=items.map(item=>item.id).filter(id=>!s.done.has(id));
      // A quick edit can resolve the flag. Keep the card until the user swipes.
      if(s.mode==='attention'&&s.focus!=null&&!ids.includes(s.focus)&&!s.done.has(s.focus))ids.unshift(s.focus);
      const remaining=new Set(ids);
      s.skips=new Set([...s.skips].filter(id=>remaining.has(id)));
      if(s.mode==='unreviewed')state.summary.pending=ids.length;
      queue=ids.filter(id=>!s.skips.has(id));
      if(queue.includes(s.focus))queue.unshift(...queue.splice(queue.indexOf(s.focus),1));
      return show();
    }).catch(failed);
  }
  return {attach};
})();
