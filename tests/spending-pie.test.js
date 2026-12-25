const test=require('node:test'),assert=require('node:assert/strict'),pie=require('../static/spending-pie.js');
test('all positive categories get distinct colors and conserved proportions',()=>{
 const s=pie.slices([['A',70],['B',20],['C',10],['Zero',0]],()=> '#112233');
 assert.equal(s.length,3);assert.equal(new Set(s.map(x=>x.color)).size,3);assert.equal(s.reduce((n,x)=>n+x.value,0),100);assert.ok(Math.abs(s.reduce((n,x)=>n+x.fraction,0)-1)<1e-12);assert.match(s[0].path,/A 94 94 0 1 1/);assert.equal(pie.slices([['A',10]],()=> '#112233')[0].path,null);assert.deepEqual(pie.slices([],()=> '#112233'),[]);
});
test('drill URL round trips escaped category and exact dates',()=>{
 const u=new URL(pie.link('Food & Drinks / Café','2026-02-01','2026-02-28'),'https://example.invalid');assert.equal(u.pathname,'/Transactions/');assert.equal(u.searchParams.get('category'),'Food & Drinks / Café');assert.equal(u.searchParams.get('start'),'2026-02-01');assert.equal(u.searchParams.get('end'),'2026-02-28');assert.equal(u.searchParams.get('spending'),'true');
});
test('overview palette adapts to each theme without repeated swatches',()=>{
 const themes=['dark','light','ocean','forest','sunset','contrast'];
 const colors=themes.map(theme=>pie.slices(Array.from({length:30},(_,i)=>[String(i),1]),pie.palette(theme)).map(x=>x.color));
 for(const palette of colors)assert.equal(new Set(palette).size,30);
 assert.equal(new Set(colors.map(c=>c[0])).size,6);
});
