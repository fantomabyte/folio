'use strict';
const FolioPush=(()=>{
  async function attach(){
    const root=$('pushDevice');
    if(!root)return;
    root.innerHTML='<h3>iPhone notifications</h3><section class="alertGroup pushCard"><strong>This device</strong><small role="status">Checking availability…</small><div></div></section>';
    const status=root.querySelector('small'),actions=root.querySelector('div'),title=root.querySelector('strong');
    const say=msg=>status.textContent=msg;
    if(!standalone||!window.isSecureContext||!('Notification' in window)||!navigator.serviceWorker||!window.PushManager){
      say('Open Folio from your iPhone Home Screen over HTTPS to set up push notifications.');return;
    }
    const button=(label,fn,style='')=>{
      const b=document.createElement('button');
      b.type='button';b.className=style;b.textContent=label;actions.append(b);
      b.onclick=async()=>{
        const buttons=actions.querySelectorAll('button');
        buttons.forEach(x=>x.disabled=true);
        try{await fn()}catch(e){say(e.message||'Try again.')}
        finally{buttons.forEach(x=>x.disabled=false)}
      };
    };
    try{
      const cfg=await api('push');
      await navigator.serviceWorker.register('/folio-worker.js');
      const reg=await navigator.serviceWorker.ready;
      let sub=await reg.pushManager.getSubscription();
      const info=sub?await api('push/status','POST',{endpoint:sub.endpoint}):{};
      if(!root.isConnected)return;
      const blocked=Notification.permission==='denied';
      if(info.active||blocked&&sub){
        title.textContent=blocked?'Blocked in iOS':'Notifications on';
        say(blocked?'Allow notifications in iPhone Settings.':info.failed?'Last delivery failed. Try a test.':'Only a private reminder appears on your Lock Screen. Open Folio for details.');
        if(!blocked)button('Send test',async()=>{
          say('Sending…');
          await api('push/test','POST',{endpoint:sub.endpoint});
          say('Accepted by Apple. Check your notifications.');
        });
        button('Turn off',async()=>{
          await api('push','DELETE',{endpoint:sub.endpoint});
          await sub.unsubscribe();await attach();
        },'secondary');
        return;
      }
      if(blocked){say('Allow notifications for Folio in iPhone Settings, then reopen this screen.');return}
      title.textContent='Private reminders';
      say('No amounts or merchant names. Apple receives your contact email for push delivery.');
      const email=document.createElement('input');
      email.type='email';email.required=true;email.placeholder='Contact email';email.autocomplete='email';
      email.setAttribute('aria-label','Push contact email');actions.append(email);
      button('Enable notifications',async()=>{
        if(!email.reportValidity())return;
        if(await Notification.requestPermission()!=='granted'){say('Permission required. Check iPhone Settings.');return}
        const key=Uint8Array.from(atob(cfg.key.replace(/-/g,'+').replace(/_/g,'/')),x=>x.charCodeAt(0));
        if(sub&&sub.options.applicationServerKey&&String(new Uint8Array(sub.options.applicationServerKey))!==String(key)){
          await sub.unsubscribe();sub=null;
        }
        sub=sub||await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});
        const {endpoint,keys}=sub.toJSON();
        if(!endpoint.startsWith('https://web.push.apple.com/'))throw Error('Use the Folio Home Screen app on iPhone.');
        await api('push','POST',{endpoint,key:keys.p256dh,auth:keys.auth,email:email.value.trim()});
        await attach();
      });
    }catch{say('Push setup unavailable. Check your connection to Folio and reopen settings.')}
  }
  return {attach};
})();
