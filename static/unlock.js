'use strict';
const el=id=>document.getElementById(id);
const message=text=>{el('message').textContent=text};
let creation;
async function post(action,body={}){
  const response=await fetch('/auth/'+action,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'Unable to unlock Folio.');
  return data;
}
function showError(error){
  message(error.name==='NotAllowedError'?'Unlock canceled or unavailable. Try again or use your password.':
    error.name==='TimeoutError'?'Check your connection to the Pi and try again.':error.message);
}
function ready(){
  location.replace(location.pathname==='/unlock'?'/Overview/':location.pathname+location.search);
}
function action(id,fn){
  el(id).onclick=async()=>{
    message('');
    el(id).disabled=true;
    try{await fn()}catch(e){showError(e)}finally{el(id).disabled=false}
  };
}
async function password(action){
  if(!el('password').reportValidity())return;
  const value=el('password').value;
  el('password').value='';
  return post(action,{password:value});
}
el('passwordForm').onsubmit=async event=>{
  event.preventDefault();
  try{if(await password('password'))ready()}catch(e){showError(e)}
};
const supported=window.PublicKeyCredential && PublicKeyCredential.parseRequestOptionsFromJSON &&
  PublicKeyCredential.parseCreationOptionsFromJSON && PublicKeyCredential.prototype.toJSON;
if(!supported){
  el('setup').open=true;el('unlock').hidden=el('register').hidden=true;
  message('Use your password on this browser.');
}
action('register',async()=>{
  const options=await password('enroll');
  if(!options)return;
  creation=PublicKeyCredential.parseCreationOptionsFromJSON(options);
  el('setup').open=false;
  el('create').hidden=false;
  el('create').focus();
  message('Continue to create your Folio passkey.');
});
action('create',async()=>{
  el('create').hidden=true;
  const credential=await navigator.credentials.create({publicKey:creation});
  await post('finish',credential.toJSON());
  ready();
});
action('unlock',async()=>{
  const publicKey=PublicKeyCredential.parseRequestOptionsFromJSON(await post('options'));
  const credential=await navigator.credentials.get({publicKey});
  await post('finish',credential.toJSON());
  ready();
});
action('revoke',async()=>{
  if(confirm('Revoke every Folio passkey and end all other sessions?')&&await password('revoke'))ready();
});
function cover(){document.documentElement.classList.toggle('cover',document.hidden)}
document.addEventListener('visibilitychange',cover);
window.addEventListener('pageshow',cover);
window.addEventListener('pagehide',()=>{el('password').value='';document.documentElement.classList.add('cover')});
