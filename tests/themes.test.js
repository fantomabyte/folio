const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const script = fs.readFileSync(path.join(__dirname,'../static/themes.js'),'utf8');
const {options,valid,resolve} = require('../static/themes.js');

test('known themes, safe default, and system mode', () => {
  assert.equal(Object.keys(options).length,7);
  for (const id of Object.keys(options)) assert.equal(valid(id),id);
  for (const id of [null,'bad','__proto__','toString']) assert.equal(valid(id),'dark');
  assert.equal(resolve('system',true),'dark');
  assert.equal(resolve('system',false),'light');
});

function browser(value, blocked=false) {
  let saved=value;
  const events={}, select={setAttribute(k,v){this[k]=v}}, media={matches:false,addEventListener(k,f){events.media=f}};
  const document={documentElement:{dataset:{}},getElementById(id){return id==='themePreference'?select:null}};
  const window={matchMedia:()=>media,localStorage:{getItem(){if(blocked)throw Error('blocked');return saved},setItem(k,v){if(blocked)throw Error('blocked');saved=v}},addEventListener(k,f){events[k]=f}};
  vm.runInNewContext(script,{window,document});
  return {window,document,select,media,events,saved:()=>saved,theme:()=>document.documentElement.dataset.theme};
}

test('restores preference, updates instantly, survives navigation and follows system changes', () => {
  const b=browser('forest'); assert.equal(b.theme(),'forest');
  assert.match(b.window.FolioThemes.markup(),/value="forest" selected/);
  b.window.FolioThemes.attach(); assert.equal(b.select.value,'forest');
  assert.equal(b.select['aria-describedby'],'themeHelp');
  b.select.value='sunset';b.select.onchange();assert.equal(b.theme(),'sunset');assert.equal(b.saved(),'sunset');
  assert.equal(browser(b.saved()).theme(),'sunset');
  b.select.value='system';b.select.onchange();assert.equal(b.theme(),'light');
  b.media.matches=true;b.events.media();assert.equal(b.theme(),'dark');
  b.events.storage({key:'folio.theme',newValue:'ocean'});assert.equal(b.theme(),'ocean');assert.equal(b.select.value,'ocean');
});

test('storage disabled does not prevent theme changes', () => {
  const b=browser(null,true);assert.equal(b.theme(),'dark');
  b.window.FolioThemes.attach();b.select.value='light';b.select.onchange();assert.equal(b.theme(),'light');
});
