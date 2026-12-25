const test=require('node:test'),assert=require('node:assert/strict'),flow=require('../static/cashflow.js');
const a={id:1,balance:10000,minimum:2000};
const d={today:'2026-12-25',payday:'2027-01-06',accounts:[a],source:1,events:[
 {account:1,date:'2026-12-26',amount:-2500},
 {account:2,date:'2026-12-26',amount:-9000},
 {account:1,date:'2026-12-27',amount:1000},
 {account:1,date:'2027-01-06',amount:-7000}]};
test('safe excludes future income, other accounts and payday',()=>{
 assert.equal(flow.safe(d).remaining,5500);
 assert.equal(flow.safe(d).days,12);
 assert.equal(flow.safe({...d,source:null}),null);
});
test('forecast windows, low balance warning and year boundary',()=>{
 assert.equal(flow.project(d,a,7).balance,8500);
 assert.equal(flow.project(d,a,7).warning,null);
 for(const n of [14,30,60]){
  const p=flow.project(d,a,n);
  assert.equal(p.warning,d.payday);
  assert.equal(p.points.length,n+1);
  assert.equal(p.low,1500);
 }
});
