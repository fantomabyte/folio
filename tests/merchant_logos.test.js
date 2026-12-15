'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const logos=require('../static/merchant-logos.js');
const catalog=require('../static/merchant/catalog.json');
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

test('bank aliases for requested merchants',()=>{
  logos.configure(catalog,{});
  for(const [input,id] of Object.entries({
    'COSTCO WHSE #0012':'costco','Spotify USA':'spotify','CITY OF ROUND ROCK UTIL':'round-rock',
    'VENMO * PAYMENT':'venmo','PETSMART1234':'petsmart','TRAC FONE WIRELESS':'tracfone',
    'ACADEMY SPORTS + OUTDOORS':'academy','SQ * COSTCO':'costco','POS DEBIT CARD VENMO':'venmo',
    'AMZN MKTP US':'amazon','QT1234':'quiktrip','H-E-B #123':'heb','Google YouTube Premium':'youtube','ATMOS ENERGY PAYMENT':'atmos-energy','SHUTTERFLY.COM':'shutterfly','DUTCH BROS TX0912':'dutch-bros','USAA INSURANCE PAYMENT':'usaa',"KOHL'S #123":'kohls','NATURAL GROCERS #12':'natural-grocers'
  }))assert.equal(logos.resolve(input),id,input);
});
test('unknown names are not substring matches',()=>{
  logos.configure(catalog,{});
  for(const input of ['PRIVATE SPOTIFYING','VENMOLOGY','QTRADING','TARGETED SOLUTIONS','Unrecognized merchant'])assert.equal(logos.resolve(input),null,input);
});
test('locally cached images and fallbacks',()=>{
  logos.configure(catalog,{costco:'png',spotify:'ico','round-rock':'https://evil.test'});
  assert.match(logos.badge('Costco',esc),/src="\/static\/merchant\/cache\/costco\.png"/);
  assert.match(logos.badge('Spotify',esc),/spotify\.ico/);
  assert.match(logos.badge('Amazon',esc),/amazon\.svg/);
  assert.match(logos.badge('City of Round Rock',esc),/merchant-initial/);
  assert.match(logos.badge('<script>',esc),/&lt;/);
  assert.doesNotMatch(logos.badge('City of Round Rock',esc),/evil\.test/);
});
