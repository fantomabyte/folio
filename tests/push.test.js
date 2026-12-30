const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync(require.resolve('../static/folio-worker.js'),'utf8');
test('push shows only generic copy and opens the private inbox',async()=>{
  const handlers={};
  let shown,opened;
  const self={
    addEventListener:(k,f)=>handlers[k]=f,
    registration:{showNotification:(title,opts)=>{shown=opts.body}},
    clients:{matchAll:async()=>[],openWindow:path=>{opened=path}}
  };
  vm.runInNewContext(source,{self,URL});
  let pending;
  const waitUntil=p=>pending=p;
  handlers.push({data:{text:()=>'secret account amount'},waitUntil});
  assert.equal(shown,'You have new alerts to review.');
  handlers.push({data:{text:()=>'test'},waitUntil});
  assert.match(shown,/Test received/);
  handlers.notificationclick({notification:{close(){}},waitUntil});
  await pending;
  assert.equal(opened,'/Overview/?inbox=1');
  assert.equal(handlers.fetch,undefined);
});
