'use strict';
(()=>{
  const root=document.documentElement;
  const protect=()=>root.classList.add('shielded');
  const reveal=()=>{if(!document.hidden)root.classList.remove('shielded')};
  const secure=location.protocol==='https:';
  let locked=false,last=Date.now(),sent=last,timeout,sequence=0;
  const limit=300000;
  function lockScreen(){
    locked=true;
    clearTimeout(timeout);
    protect();
    document.getElementById('privacyShield').textContent='Folio locked';
  }
  async function session(action){
    const response=await fetch('/auth/'+action,{method:'POST',headers:{'Content-Type':'application/json'},
      body:'{}',cache:'no-store',signal:AbortSignal.timeout(6000)});
    if(!response.ok)throw Error('Session ended');
    return response.json();
  }
  function expire(){
    if(locked)return;
    lockScreen();
    location.replace('/unlock');
  }
  async function lock(){
    if(locked)return;
    lockScreen();
    try{await session('lock')}catch{}
    location.replace('/unlock');
  }
  window.FolioSession=secure?{expire}:null;
  function schedule(){
    clearTimeout(timeout);
    timeout=setTimeout(lock,Math.max(0,limit-(Date.now()-last)));
  }
  function active(event){
    if(!event.isTrusted||locked||document.hidden||root.classList.contains('shielded'))return;
    const now=Date.now();
    if(now-last>=limit){lock();return}
    last=now;
    schedule();
    if(now-sent>=15000){
      sent=now;
      session('activity').catch(expire);
    }
  }
  async function resume(){
    if(locked||document.hidden)return;
    if(!secure){reveal();return}
    if(Date.now()-last>=limit){lock();return}
    const id=++sequence;
    try{
      await session('check');
      if(id===sequence&&!locked)reveal();
    }catch{if(id===sequence)expire()}
  }
  function hide(){sequence++;protect()}
  document.addEventListener('visibilitychange',()=>document.hidden?hide():resume());
  window.addEventListener('pagehide',hide);
  window.addEventListener('pageshow',e=>{if(e.persisted){if(locked)location.replace('/unlock');else resume()}});
  if(navigator.standalone||matchMedia('(display-mode: standalone)').matches){
    window.addEventListener('blur',hide);
    window.addEventListener('focus',()=>{if(root.classList.contains('shielded'))resume()});
  }
  if(document.hidden)hide();
  if(!secure)return;
  const button=document.getElementById('lockNow');
  button.hidden=false;
  button.onclick=lock;
  for(const name of ['pointerdown','keydown','touchstart','wheel','input']){
    document.addEventListener(name,active,{capture:true,passive:true});
  }
  schedule();
})();
