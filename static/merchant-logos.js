'use strict';
// Public catalog only. All images are loaded from Folio's own static directory.
const MerchantLogos = (() => {
  const legacy = {amazon:'svg', quiktrip:'svg', target:'svg'};
  const builtin = [
    {id:'amazon', aliases:['amazon','amzn']},
    {id:'quiktrip', aliases:['quiktrip','quik trip','qt']},
    {id:'target', aliases:['target']}
  ];
  let aliases=[], cached={};
  const validId = s => typeof s==='string' && /^[a-z0-9-]+$/.test(s);
  function normalize(name) {
    return String(name??'').normalize('NFKD').replace(/[\u0300-\u036f]/g,'')
      .toLowerCase().replace(/[^a-z0-9]+/g,' ').trim().replace(/\s+/g,' ');
  }
  function configure(catalog=builtin, index={}) {
    if(!Array.isArray(catalog)) catalog=builtin;
    aliases=catalog.flatMap(b=>validId(b?.id)&&Array.isArray(b.aliases)?b.aliases
      .filter(a=>typeof a==='string' && normalize(a))
      .map(a=>({key:normalize(a),id:b.id})):[])
      .sort((a,b)=>b.key.length-a.key.length);
    cached=Object.fromEntries(Object.entries(index??{}).filter(([id,ext])=>validId(id)&&['png','ico','webp','jpg'].includes(ext)));
  }
  function resolve(name) {
    const raw=normalize(name);
    const n=raw.replace(/^(?:(?:sq|tst|sp|pos|checkcard|debit card) )+/, '');
    return aliases.find(({key})=>n===key||n.startsWith(key+' ')||
      (n.startsWith(key)&&/^[0-9]/.test(n.slice(key.length))))?.id??null;
  }
  function badge(name,esc) {
    const id=resolve(name), initial=(String(name??'').trim()[0]||'?').toUpperCase();
    const ext=id && (Object.hasOwn(cached,id)?cached[id]:null);
    const path=ext?`cache/${id}.${ext}`:(id&&Object.hasOwn(legacy,id)?`${id}.${legacy[id]}`:null);
    if(path) return `<img class="merchant-logo" src="/static/merchant/${path}" alt="" width="28" height="28" loading="lazy" data-merchant-initial="${esc(initial)}">`;
    return `<span class="merchant-initial" aria-hidden="true">${esc(initial)}</span>`;
  }
  async function load() {
    const get=async path=>{try{const r=await fetch(path,{cache:'no-cache'});return r.ok?await r.json():null}catch{return null}};
    const [catalog,index]=await Promise.all([get('/static/merchant/catalog.json'),get('/static/merchant/cache/index.json')]);
    configure(catalog??builtin,index??{});
  }
  configure();
  return {configure,normalize,resolve,badge,load};
})();
if(typeof module!=='undefined'&&module.exports) module.exports=MerchantLogos;
