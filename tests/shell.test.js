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
