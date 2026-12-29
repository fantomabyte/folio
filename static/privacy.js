'use strict';
// Presentation-only masking. No storage, API calls or mutation of financial records.
const FolioPrivacy=(()=>{
  const currency=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
  const pattern= /(?:[-−]\s*)?\$\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?!\d|[.,]\d)/g;
  function createMask(random=Math.random){
    const map=new Map();
    return n=>{
      if(!Number.isSafeInteger(n)||n===0)return n;
      const abs=Math.abs(n);
      if(!map.has(abs)){
        // Broad magnitude bands preserve plausible display widths, not actual ratios.
        const magnitude=Math.max(2,Math.floor(Math.log10(abs))),min=10**(magnitude-1),max=Math.min(Number.MAX_SAFE_INTEGER,10**(magnitude+1)-1);
        let fake=min+Math.floor(random()*(max-min+1));
        fake=Math.min(max,Math.max(min,fake));
        if(fake===abs)fake=fake===max?min:fake+1;
        map.set(abs,fake);
      }
      return Math.sign(n)*map.get(abs);
    };
  }
  function maskText(text,mask){return text.replace(pattern,s=>{
    const negative=/^[-−]/.test(s),n=Math.round(Number(s.replace(/[^\d.]/g,''))*100);
    return Number.isSafeInteger(n)?currency.format(mask(negative?-n:n)/100):s;
  });}
  let enabled=false,mask=createMask(),observer=null,refresh=()=>{},printing=false;
  let textRecords=new WeakMap(),attrRecords=new WeakMap();
  const attrs=['title','aria-label','alt','placeholder'];
  const excluded='script,style,textarea,svg defs';
  const allowed='[data-go],.home-pages button,#homeStyle,.phone-date button,[data-period],[data-tx-page],#sortDirection,#clearDates,[data-cal-day],[data-cal-action],[data-fm="reload"],#lockNow,#privacyToggle,#railToggle,#morePages,#dismissSync,#retryLaunch,.view-picker button,.paycheck-steps button,.plan-actions button,[data-account-register]';
  function applyText(node){
    if(node.parentElement?.closest(excluded))return;
    const old=textRecords.get(node),current=node.data;
    if(!enabled){if(old&&current===old.masked)node.data=old.raw;return;}
    if(old&&current===old.masked)return;
    const next=maskText(current,mask);
    if(next!==current){textRecords.set(node,{raw:current,masked:next});node.data=next;}
    else textRecords.delete(node);
  }
  function applyAttrs(el){
    if(el.closest(excluded))return;
    let records=attrRecords.get(el);if(!records){records=new Map();attrRecords.set(el,records);}
    for(const key of attrs){const current=el.getAttribute(key),old=records.get(key);if(current===null){records.delete(key);continue;}
      if(!enabled){if(old&&current===old.masked)el.setAttribute(key,old.raw);continue;}
      if(old&&current===old.masked)continue;
      const next=maskText(current,mask);if(next!==current){records.set(key,{raw:current,masked:next});el.setAttribute(key,next);}else records.delete(key);
    }
  }
  function scan(root=document.body){
    if(root.nodeType===3){applyText(root);return;}
    if(root.nodeType!==1)return;
    applyAttrs(root);
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);
    while(walker.nextNode()){const n=walker.currentNode;if(n.nodeType===3)applyText(n);else applyAttrs(n);}
  }
  function set(value){
    if(enabled===!!value)return;
    observer?.disconnect();
    enabled=!!value;
    if(enabled){mask=createMask();const modal=document.getElementById('modal');if(modal?.open)modal.close();document.getElementById('fields')?.replaceChildren();}
    document.documentElement.toggleAttribute('data-scramble',enabled);
    const button=document.getElementById('privacyToggle');button.setAttribute('aria-pressed',String(enabled));button.textContent=enabled?'Scramble: On':'Scramble: Off';
    document.getElementById('privacyBanner').hidden=!enabled;
    if(!enabled){scan();textRecords=new WeakMap();attrRecords=new WeakMap();}
    refresh();
    if(enabled){scan();observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attrs});}
  }
  function attach(onChange){
    refresh=onChange;
    observer=new MutationObserver(records=>{if(!enabled)return;for(const r of records){if(r.type==='childList'){for(const n of r.addedNodes)scan(n);}else if(r.type==='characterData')applyText(r.target);else applyAttrs(r.target);}});
    document.getElementById('privacyToggle').onclick=()=>set(!enabled);
    // Capture before the existing direct/delegated handlers. Never modify form values.
    document.addEventListener('click',e=>{
      if(!enabled)return;const target=e.target.closest?.('button,a,input[type=file]');if(!target)return;
      if(target.matches('button')&&target.matches(allowed))return;
      if(target.matches('a[data-drill]')&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey&&e.button===0)return;
      e.preventDefault();e.stopImmediatePropagation();
    },true);
    document.addEventListener('submit',e=>{if(enabled){e.preventDefault();e.stopImmediatePropagation();}},true);
    window.addEventListener('beforeprint',()=>{if(!enabled){printing=true;set(true);}else scan();});
    window.addEventListener('afterprint',()=>{if(printing){printing=false;set(false);}});
  }
  return {createMask,maskText,attach,active:()=>enabled,number:n=>enabled?mask(n):n};
})();
if(typeof module!=='undefined')module.exports=FolioPrivacy;
