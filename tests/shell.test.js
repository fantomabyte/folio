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
