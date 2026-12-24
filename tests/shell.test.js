const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require.resolve('../static/app.js'), 'utf8');
const groups = vm.runInNewContext(source.slice(source.indexOf('const shellGroups ='),source.indexOf('function renderShell()'))+'shellGroups');
const routes = vm.runInNewContext(source.match(/const routes=([^;]+);/)[1].replace(/^/,'(')+')');
test('each original destination is reachable exactly once',()=>{
  const pages = Array.from(groups).flatMap(([root,,, ...children])=>[root,...children]);
  assert.equal(groups.length,7);
  assert.equal(pages.length,11);
  assert.deepEqual(pages.sort(),Object.keys(routes).sort());
});
test('section labels and inline icon paths are present',()=>{
  for(const [,label,path] of groups){
    assert.ok(label.trim());
    assert.match(path,/^M[0-9a-zA-Z .-]+$/);
  }
});
test('compact navigation works without browser storage',()=>{
  const classes = new Set();
  const attributes = {};
  const toggle = {setAttribute:(k,v)=>attributes[k]=v};
  const context = {document:{body:{classList:{
    contains:k=>classes.has(k),toggle:(k,v)=>v?classes.add(k):classes.delete(k)
  }}},$:()=>toggle};
  vm.runInNewContext(source.slice(source.indexOf('function setCompact('),source.indexOf('function render(){')),context);
  assert.equal(attributes['aria-expanded'],'true');
  toggle.onclick();
  assert.equal(attributes['aria-expanded'],'false');
  toggle.onclick();
  assert.equal(attributes['aria-expanded'],'true');
});

test('phone navigation exposes all destinations, including secondary pages',()=>{
  const labels=vm.runInNewContext(source.slice(source.indexOf('const phoneLabels'),source.indexOf('function phoneMenu'))+'phoneLabels');
  const tabs=[],links=[];
  const more={children:[],addEventListener(){},set innerHTML(value){
    links.push(...Array.from(value.matchAll(/data-go="([^"]+)"/g),m=>m[1]));
  }};
  let toggle;
  const nav={children:groups.map(([go])=>({dataset:{go},classList:{add(){}},append(el){tabs.push(el.textContent)}})),
    insertAdjacentHTML(){toggle={classList:{toggle(_,active){toggle.active=active}}}}};
  const ctx={document:{createElement:()=>({})},shellGroups:groups,esc:String,phoneLabels:labels,
    $:key=>key==='mobileMore'?more:toggle,phoneLayout:{addEventListener(){}}};
  vm.runInNewContext(source.slice(source.indexOf('function phoneMenu'),source.indexOf('function labelPhoneTable'))+'phoneMenu(nav,"Bills");phoneMenu(nav,"Reports")',{...ctx,nav});
  assert.deepEqual(tabs,['Home','Activity','Accounts','Plan']);
  assert.equal(toggle.active,true);
  assert.deepEqual([...Object.keys(labels),...links,'Rules','Budgets'].sort(),Object.keys(routes).sort());
});

test('mobile records retain controls and map headings to the correct cells',()=>{
  const cells=['Select','Merchant / card','Amount',''].map((_,cellIndex)=>({cellIndex,colSpan:1,dataset:{}}));
  const handler=()=>true;
  cells[0].onclick=handler;
  const table={tHead:{rows:[{cells:['Select','Merchant / card','Amount',''].map(textContent=>({textContent}))}]},
    tBodies:[{rows:[{cells}]}],classList:{add(name){assert.equal(name,'phone-records')}}};
  vm.runInNewContext(source.slice(source.indexOf('function labelPhoneTable'),source.indexOf('function preparePhoneTables'))+'labelPhoneTable(table)',{table});
  assert.deepEqual(cells.map(c=>c.dataset.column),['Select','Merchant / card','Amount',undefined]);
  assert.equal(cells[0].onclick,handler);
});

test('balance groups use signed totals, subtype priority and session expansion',()=>{
  const ui=fs.readFileSync(require.resolve('../static/workspace-ui.js'),'utf8');
  const accounts=[
    {name:'Debit',kind:'cash',deposit_type:'checking',balance:150},
    {name:'Second checking',kind:'cash',balance:250},
    {name:'Reserve',kind:'cash',deposit_type:'savings',balance:70},
    {name:'Wallet',kind:'cash',balance:22},
    {name:'Card',kind:'credit',balance:-900}
  ];
  const html=vm.runInNewContext(ui.slice(ui.indexOf('const expandedBalances'),ui.indexOf('function dashboard()'))+
    "expandedBalances.add('checking');balanceGroups(accounts)",{accounts,FolioCalendar:{sortAccounts:x=>x},money:String,esc:String});
  assert.equal((html.match(/<details/g)||[]).length,3);
  assert.doesNotMatch(html,/data-kind="cash"/);
  assert.match(html,/data-kind="checking" open/);
  assert.match(html,/Checking <small>\(3\)[\s\S]*?>422<\/strong>/);
  assert.match(html,/class="negative">-900/);
  assert.equal((html.match(/ open>/g)||[]).length,1);
});

test('failed launch enables retry without repeating writes',async()=>{
  const nodes={retryLaunch:{},launchStatus:{isConnected:true},primary:{}};
  let attempts=0;
  const env={$:id=>nodes[id],AbortController,setTimeout,clearTimeout,
    refresh:async signal=>{assert.equal(signal.aborted,false);if(++attempts===1)throw Error('Unavailable')}};
  const open=vm.runInNewContext(source.slice(source.indexOf('async function openWorkspace()'),source.indexOf("$('retryLaunch').onclick"))+'openWorkspace',env);
  await open();
  assert.equal(nodes.retryLaunch.hidden,false);
  assert.equal(nodes.retryLaunch.disabled,false);
  await open();
  assert.equal(attempts,2);
  assert.equal(nodes.retryLaunch.hidden,true);
});

test('standalone back only goes back within Folio history',()=>{
  let back=0;
  const button={},history={state:null,back:()=>back++};
  vm.runInNewContext(source.slice(source.indexOf("$('appBack').onclick"),source.indexOf('async function refresh(')),{$:()=>button,history});
  button.onclick();
  assert.equal(back,0);
  history.state={folioPage:true};
  button.onclick();
  assert.equal(back,1);
});
