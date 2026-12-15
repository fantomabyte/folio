const test=require('node:test'),assert=require('node:assert/strict'),privacy=require('../static/privacy.js'),pie=require('../static/spending-pie.js');
test('display-only masking is stable, nonidentical, signed and integer-cent',()=>{
 const mask=privacy.createMask(()=>0.31);
 for(const n of [1,8,99,100,8650,514161,13987680]){
   assert.notEqual(mask(n),n);assert.equal(mask(n),mask(n));assert.equal(mask(-n),-mask(n));assert.ok(Number.isSafeInteger(mask(n)));assert.ok(mask(n)>0);
 }
 assert.equal(mask(0),0);assert.equal(mask(NaN),NaN);
});
test('dollar text, repeated values, notes and title punctuation use the same mask',()=>{
 const mask=privacy.createMask(()=>0.31),format=n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n/100);
 const text='Charge -$86.50, refund $86.50; $1,234.56. Note $25 and $2.5; order 123-1234567-1234567, 12-14-2026.';
 assert.equal(privacy.maskText(text,mask),`Charge ${format(mask(-8650))}, refund ${format(mask(8650))}; ${format(mask(123456))}. Note ${format(mask(2500))} and ${format(mask(250))}; order 123-1234567-1234567, 12-14-2026.`);
});
test('masked pie proportions use display values and preserve category drilldown',()=>{
 const data=[['A',100],['B',300]],s=pie.slices(data,()=> '#123456',n=>n===100?200:100);
 assert.equal(s[0].value,100);assert.equal(s[0].fraction,2/3);assert.ok(Math.abs(Math.hypot(s[0].dx,s[0].dy)-2)<1e-10);assert.deepEqual(data,[['A',100],['B',300]]);assert.equal(pie.slices([['A',100]],()=> '#123456')[0].dx,0);
});
