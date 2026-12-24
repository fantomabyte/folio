'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),p=require('../static/polish.js');
test('category icons cover standard and custom common categories without injecting input',()=>{
 for(const [name,key] of [['Education','education'],['Auto & Transport','car'],['Cash & Checks','cash'],['Charitable Donations','heart'],['Dining & Drinks','dining'],['Entertainment & Recreation','entertainment'],['Groceries','cart'],['Health & Wellness','health'],['Shopping','bag'],['Travel & Vacation','plane'],['Loan Payment','loan'],['Credit Card Payment','card'],['EMF/Buffer','buffer'],['Investment','invest'],['Software & Tech','tech'],['Pets','pet']])assert.equal(p.categoryKey(name),key);
 assert.ok(p.categoryIcon('<script>alert(1)</script>').includes('aria-hidden="true"'));assert.ok(!p.categoryIcon('<script>alert(1)</script>').includes('<script>'));
});
test('overview age uses UTC latest success, distinguishes failures and never synced',()=>{
 const now=Date.parse('2026-12-15T15:30:00Z');
 assert.equal(p.syncText([{synced_at:'2026-12-15 13:00:00'},{synced_at:'2026-12-15 15:20:00'}],now).text,'Last sync 10 min ago');
 assert.equal(p.syncText([{synced_at:null,error_code:"FAIL"},{synced_at:"2026-12-15 15:28:00"}],now).text,"Last sync 2 min ago · some failed");
 assert.equal(p.syncText([{synced_at:'2026-12-15 15:29:00',error_code:'FAIL'}],now).text,'Last sync 1 min ago · some failed');
 assert.equal(p.syncText([{synced_at:null}],now).text,'Some accounts not yet synced');
 assert.equal(p.syncText([],now).text,'No accounts linked');
});
