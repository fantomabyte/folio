'use strict';
// Local SVGs, static paths only. No remote icon/font dependencies.
const FolioPolish=(()=>{
 const icons={
  car:'<path d="M4 15V9l2-5h12l2 5v6M4 10h16M3 15h18v4H3zM6 19v2m12-2v2M6 13h2m8 0h2"/>',
  cash:'<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M6 9h1m10 6h1"/>',
  heart:'<path d="M12 20 4 12C-1 5 8 1 12 7c4-6 13-2 8 5z"/>',
  dining:'<path d="M4 3v7a3 3 0 0 0 6 0V3M7 3v18M17 3c-3 3-4 7-3 10h5M19 3v18"/>',
  entertainment:'<path d="m4 5 15 3-2 13-15-3zM7 2l15 3M8 12h1m5 1h1m-8 3c2 3 5 3 7 0"/>',
  cart:'<path d="M2 3h3l3 12h11l3-9H6M9 18h10"/><circle cx="9" cy="21" r="1"/><circle cx="18" cy="21" r="1"/>',
  health:'<path d="M12 21 3 12C-1 4 8 1 12 7c4-6 13-3 9 5zM5 12h4l2-4 2 7 2-3h4"/>',
  bag:'<path d="M5 8h14l2 13H3zM8 9V6a4 4 0 0 1 8 0v3"/>',
  plane:'<path d="m2 12 8 2 6 7 2-1-3-8 6-5c2-2 0-4-2-2l-6 5-8-3-2 2 6 5"/>',
  home:'<path d="m2 11 10-8 10 8M5 10v11h14V10M10 21v-7h4v7"/>',
  bill:'<path d="M5 3h14v18l-3-2-4 2-4-2-3 2zM8 7h8M8 11h8M8 15h5"/>',
  gift:'<path d="M3 8h18v4H3zM5 12v9h14v-9M12 8v13M12 8C3 9 5 1 9 4l3 4c9 1 7-7 3-4z"/>',
  education:'<path d="m2 9 10-5 10 5-10 5zM6 11v6c4 3 8 3 12 0v-6M22 9v8"/>',
  transfer:'<path d="M3 8h17l-4-4M21 16H4l4 4M20 8l-4 4M4 16l4-4"/>',
  card:'<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M2 10h20M6 15h4"/>',
  savings:'<path d="M3 10 6 6h10l4 4h2v6h-3l-2 4h-3v-3h-4v3H7l-2-5H2V9M9 9h5M17 11h1"/>',
  tech:'<rect x="4" y="3" width="16" height="13" rx="2"/><path d="M2 20h20M8 20l1-4m7 4-1-4"/>',
  pet:'<circle cx="5" cy="8" r="2"/><circle cx="10" cy="5" r="2"/><circle cx="15" cy="5" r="2"/><circle cx="20" cy="8" r="2"/><path d="M12 10c-3 0-8 5-8 8 0 5 5 1 8 1s8 4 8-1c0-3-5-8-8-8z"/>',
  work:'<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V3h8v4M3 13h18M10 13v2h4v-2"/>',
  loan:'<path d="M3 9 12 3l9 6H3zM5 10v7m5-7v7m4-7v7m5-7v7M3 19h18v2H3z"/>',
  buffer:'<path d="M12 2 21 5v7c0 5-6 9-9 10-3-1-9-5-9-10V5zM8 12l3 3 5-6"/>',
  invest:'<path d="M3 21V3m0 18h18M6 16l5-5 4 3 6-8m-5 0h5v5"/>',
  other:'<path d="M3 3h10l8 8-10 10-8-8z"/><circle cx="8" cy="8" r="1.5"/>'
 };
 function categoryKey(name){const n=String(name).toLowerCase();const pairs=[[/auto|transport|fuel|parking|car maintenance|vehicle/,'car'],[/charit|donation/,'heart'],[/cash|check|income|salary|payroll/,'cash'],[/dining|restaurant|coffee|food & drink/,'dining'],[/entertain|recreat|hobb|music|game/,'entertainment'],[/grocer/,'cart'],[/health|wellness|fitness|medical|pharmacy/,'health'],[/shop|cloth|personal care/,'bag'],[/travel|vacation/,'plane'],[/housing|mortgage|rent|home/,'home'],[/bill|utilit|insurance|tax|fee/,'bill'],[/gift/,'gift'],[/educat|school|tuition|childcare/,'education'],[/credit card payment/,'card'],[/loan|debt/,'loan'],[/buffer|emergency|emf/,'buffer'],[/invest/,'invest'],[/saving/,'savings'],[/transfer/,'transfer'],[/software|tech|electron/,'tech'],[/pet/,'pet'],[/business|work/,'work']];return pairs.find(([re])=>re.test(n))?.[1]||'other';}
 function categoryIcon(name){return `<svg class="category-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${icons[categoryKey(name)]}</svg>`;}
 // The latest success reflects partial syncs too.
 function syncText(items,now=Date.now()){
  if(!items?.length)return {text:'No accounts linked',title:''};
  const dates=items.map(i=>i.synced_at?Date.parse(String(i.synced_at).replace(' ','T')+(/(?:Z|[+-]\d\d:\d\d)$/.test(i.synced_at)?'':'Z')):NaN);
  const valid=dates.filter(Number.isFinite);if(!valid.length)return {text:'Some accounts not yet synced',title:'At least one institution has no successful sync.'};
  const age=Math.max(0,Math.floor((now-Math.max(...valid))/60000)),hours=Math.floor(age/60),days=Math.floor(hours/24);
  const elapsed=days?`${days} day${days===1?'':'s'}`:hours?`${hours} hour${hours===1?'':'s'}`:age?`${age} min`:'just now';
  return {text:`Last sync ${elapsed}${age?' ago':''}${items.some(i=>i.error_code)?' · some failed':valid.length<items.length?' · some pending':''}`,title:'Latest successful institution sync: '+new Date(Math.max(...valid)).toLocaleString()};
 }
 let syncTimer,syncSerial=0;
 function syncAge(el,page,plaid,getStatus){clearInterval(syncTimer);const serial=++syncSerial;el.hidden=page!=='Overview';if(el.hidden)return;let busy=false;const update=()=>{const r=syncText(plaid?.items);el.textContent=r.text;el.title=r.title;};update();syncTimer=setInterval(async()=>{if(busy||serial!==syncSerial)return;busy=true;try{if(getStatus){const next=await getStatus();if(serial!==syncSerial)return;plaid=next;}update();}catch{if(serial===syncSerial){update();el.title+=' (Unable to refresh local status)';}}finally{busy=false;}},60000);}
 const groups=[['Everyday','😀','👍','❤️','⭐','✅','🎁','🎉','📌','💡','🛒','🏠','🚗','✈️','☕','🍕','🍔','🥗','🍎'],['Money and bills','💵','💳','🏦','💰','🧾','📈','💸','🔁','💲','🏷️','🛠️','⛽','⚡','💧','📱','💻'],['Family and activities','🎹','🎵','🎸','🎮','🎬','🎨','📚','🎓','⚽','🏈','🏋️','🏃','🐶','🐾','🩺','💊','🧳','🏕️','🎄','🎂']];
 function attachEmoji(root){const field=root.querySelector('#txNote'),toggle=root.querySelector('#emojiToggle'),picker=root.querySelector('#emojiPicker');if(!field||!toggle||!picker)return;
  let start=field.selectionStart,end=field.selectionEnd;const remember=()=>{start=field.selectionStart;end=field.selectionEnd};for(const event of ['select','keyup','click','input','blur'])field.addEventListener(event,remember);
  picker.innerHTML=groups.map(([label,...values])=>`<div class="emoji-group"><strong>${label}</strong><div class="emoji-grid">${values.map(v=>`<button type="button" class="ghost" data-emoji="${v}" aria-label="Insert ${v}">${v}</button>`).join('')}</div></div>`).join('');
  const close=()=>{picker.hidden=true;toggle.setAttribute('aria-expanded','false');};toggle.onclick=()=>{if(!picker.hidden){close();return;}picker.hidden=false;toggle.setAttribute('aria-expanded','true');picker.querySelector('button')?.focus();};picker.onclick=e=>{const b=e.target.closest('[data-emoji]');if(!b)return;const v=b.dataset.emoji;if(field.value.length-(end-start)+v.length>field.maxLength)return;field.setRangeText(v,start,end,'end');field.dispatchEvent(new Event('input',{bubbles:true}));close();field.focus();};picker.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();toggle.focus();}};
 }
 return {categoryKey,categoryIcon,syncText,syncAge,attachEmoji};
})();
if(typeof module!=='undefined')module.exports=FolioPolish;
