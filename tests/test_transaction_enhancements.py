"""Synthetic regression coverage for amount rules, historical updates and allocations."""
import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from fastapi.testclient import TestClient
import app as m
import finance


class TransactionEnhancements(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for k in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,k,getattr(m,k))
        m.DB=Path(self.tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False
        m.init();self.client=TestClient(m.app)
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Test card','credit',-20000)")

    def tx(self,amount=-10000,merchant='Store',category='Shopping',tags='',note=''):
        with m.db() as c:
            return c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,tags,note) VALUES(1,?,?,?,?,?,?)',(date.today().isoformat(),merchant,amount,category,tags,note)).lastrowid

    def rule(self,**kw):return dict(merchant='Store',direction='expense',category='Groceries',**kw)
    def parts(self):return [{'category':'Groceries','amount':-5000},{'category':'Shopping','amount':-2500},{'category':'Software & Tech','amount':-500,'tags':'work','ignored':'budget','note':'part note'},{'category':'Dining & Drinks','amount':-2000}]
    def split(self,id,parts=None,amount=-10000):return self.client.put(f'/api/transactions/{id}/splits',json={'expected_amount':amount,'parts':self.parts() if parts is None else parts})
    def post(self,path,data):return self.client.post('/api/finance/'+path,json=data)
    def txs(self):return self.client.get('/api/state').json()['transactions']
    def report(self):return self.client.get('/api/finance').json()

    def test_mortgage_reporting_date(self):
        first=self.tx(merchant='Mortgage',category='Housing')
        self.tx(merchant='Mortgage',category='Housing')
        prev=finance.shift_month(date.today().replace(day=1),-1).isoformat()
        url=f'/api/transactions/{first}'
        payload={'category':'Housing','reporting_date':prev}
        self.client.patch(url,json=payload).raise_for_status()
        def overview(period):
            return self.client.get('/api/workspace',params={'period':period}).json()
        self.assertEqual(overview('current_month')['summary']['expense'],10000)
        last=overview('last_month')
        self.assertEqual(last['summary']['expense'],10000)
        self.assertEqual(last['transactions'][0]['posted'],date.today().isoformat())
        page=self.client.get('/api/transactions/page',params={'start':prev,'end':prev}).json()
        self.assertEqual([r['id'] for r in page['transactions']],[first])
        self.assertEqual(self.report()['summary']['expense'],10000)
        self.assertEqual(self.client.get('/api/finance',params={'month':prev[:7]}).json()['summary']['expense'],10000)
        exported=list(csv.DictReader(io.StringIO(self.client.get('/api/export').text)))
        self.assertEqual(sum(row['reporting_date']==prev for row in exported),1)
        with m.db() as c:
            self.assertEqual(c.execute('SELECT posted FROM transactions WHERE id=?',(first,)).fetchone()[0],date.today().isoformat())
            audit=c.execute('SELECT MAX(id) FROM audit').fetchone()[0]
        self.client.post(f'/api/audit/{audit}/undo',json={}).raise_for_status()
        self.assertEqual(overview('current_month')['summary']['expense'],20000)
        self.assertEqual(overview('last_month')['summary']['expense'],0)

    def test_split_date_survives_refresh_and_reset(self):
        tx=self.tx()
        self.split(tx).raise_for_status()
        url=f'/api/transactions/{tx}'
        def edit(value):
            return self.client.patch(url,json={'category':'Shopping','reporting_date':value})
        self.assertEqual(edit('2026-11-31').status_code,422)
        edit('2020-11-30').raise_for_status()
        self.client.patch(url,json={'category':'Shopping','note':'updated'}).raise_for_status()
        with m.db() as c:
            c.execute("UPDATE transactions SET posted='2020-12-01' WHERE id=?",(tx,))
            november=finance.eligible(c,date(2020,11,1),date(2020,12,1))
            self.assertEqual(sum(r['amount'] for r in november),-9500)
            self.assertFalse(finance.eligible(c,date(2020,11,1),date(2020,12,1),bank_records=True))
        edit('2020-12-01').raise_for_status()
        with m.db() as c:
            self.assertIsNone(c.execute('SELECT * FROM tx_dates WHERE tx_id=?',(tx,)).fetchone())
            self.assertEqual(sum(r['amount'] for r in finance.eligible(c,date(2020,12,1),date(2021,1,1))),-9500)

    def test_existing_schema_upgrade_is_idempotent(self):
        with m.db() as c:
            c.execute('DROP TABLE fm_rules');c.execute('CREATE TABLE fm_rules(id INTEGER PRIMARY KEY,merchant TEXT,direction TEXT,category TEXT,tags TEXT,ignored TEXT,enabled INTEGER)')
            c.execute("INSERT INTO fm_rules VALUES(1,'Old','any','Shopping','','',1)")
        m.init();m.init()
        with m.db() as c:self.assertEqual(tuple(c.execute('SELECT merchant,amount FROM fm_rules').fetchone()),('Old',None))

    def test_amount_priority_direction_and_future_only(self):
        id=self.tx(-2000,category='Uncategorized');other=self.tx(-1999,category='Uncategorized');income=self.tx(2000,category='Uncategorized')
        self.assertEqual(self.post('rule',self.rule()).status_code,200)
        self.assertEqual(self.post('rule',{**self.rule(amount=2000),'category':'Software & Tech'}).status_code,200)
        self.assertTrue(all(t['category']=='Uncategorized' for t in self.txs()))
        with m.db() as c:
            self.assertTrue(finance.apply_new_rule(c,id));self.assertTrue(finance.apply_new_rule(c,other));self.assertFalse(finance.apply_new_rule(c,income))
        self.assertEqual({t['id']:t['category'] for t in self.txs()},{id:'Software & Tech',other:'Groceries',income:'Uncategorized'})
        self.assertEqual(self.post('rule',self.rule(amount=-1)).status_code,422)

    def test_historical_rules_require_current_preview_preserve_notes_splits_and_audit(self):
        id=self.tx(-10000,tags='old',note='Keep me');other=self.tx(-9999);split=self.tx();removed=self.tx()
        self.assertEqual(self.split(split).status_code,200)
        with m.db() as c:c.execute('INSERT INTO plaid_removed VALUES(?)',(removed,))
        r=self.rule(amount=10000,apply_historical=True,tags='new',ignored='budget')
        self.assertEqual(self.post('rule',r).status_code,409)
        p=self.post('rule/preview',r).json();self.assertEqual((p['historical_matches'],p['historical_changes'],p['split_skipped'],p['previously_classified']),(2,1,1,1))
        with m.db() as c:c.execute('UPDATE transactions SET note=? WHERE id=?',('Changed',id))
        self.assertEqual(self.post('rule',{**r,'preview_digest':p['digest']}).status_code,409)
        p=self.post('rule/preview',r).json()
        result=self.post('rule',{**r,'preview_digest':p['digest']});self.assertEqual(result.status_code,200);self.assertEqual(result.json()['historical_changes'],1)
        rows={t['id']:t for t in self.txs()};self.assertEqual((rows[id]['category'],rows[id]['tags'],rows[id]['note'],rows[id]['ignored']),('Groceries','new','Changed','budget'));self.assertEqual(rows[other]['category'],'Shopping');self.assertEqual(len(rows[split]['splits']),4)
        with m.db() as c:audit=c.execute('SELECT MAX(id) FROM audit WHERE tx_id=?',(id,)).fetchone()[0]
        self.assertEqual(self.client.post(f'/api/audit/{audit}/undo',json={}).status_code,200)
        self.assertEqual(next(t for t in self.txs() if t['id']==id)['tags'],'old')

    def test_notes_rule_future_history_preview_and_undo(self):
        old=self.tx(note='Original note');split=self.tx(note='Split parent');self.assertEqual(self.split(split).status_code,200)
        body=self.rule(note='Piano',apply_historical=True)
        preview=self.post('rule/preview',body).json()
        self.assertEqual(preview['historical_changes'],1);self.assertEqual(preview['notes_replaced'],1);self.assertEqual(preview['split_skipped'],1)
        self.assertEqual(self.post('rule',body).status_code,409)
        res=self.post('rule',{**body,'preview_digest':preview['digest']});self.assertEqual(res.status_code,200)
        with m.db() as c:
            self.assertEqual(c.execute('SELECT note FROM transactions WHERE id=?',(old,)).fetchone()[0],'Piano')
            self.assertEqual(c.execute('SELECT note FROM transactions WHERE id=?',(split,)).fetchone()[0],'Split parent')
            audit=c.execute('SELECT id FROM audit WHERE tx_id=? ORDER BY id DESC',(old,)).fetchone()[0]
        self.assertEqual(self.client.post('/api/audit/'+str(audit)+'/undo',json={}).status_code,200)
        with m.db() as c:self.assertEqual(c.execute('SELECT note FROM transactions WHERE id=?',(old,)).fetchone()[0],'Original note')
        new=self.tx(category='Uncategorized');
        with m.db() as c:
            self.assertTrue(finance.apply_new_rule(c,new));self.assertEqual(c.execute('SELECT note FROM transactions WHERE id=?',(new,)).fetchone()[0],'Piano')
        rules=self.report()['rules'];self.assertEqual(rules[0]['note'],'Piano')

    def test_note_only_rule_is_allowed(self):
        self.assertEqual(self.post('rule',{'merchant':'Store','note':'Piano'}).status_code,200)
        id=self.tx(category='Uncategorized')
        with m.db() as c:
            self.assertTrue(finance.apply_new_rule(c,id));self.assertEqual(c.execute('SELECT note FROM transactions WHERE id=?',(id,)).fetchone()[0],'Piano')

    def test_split_conservation_reports_filters_export_and_undo(self):
        id=self.tx(note='Original note');self.assertEqual(self.split(id).status_code,200)
        t=self.txs()[0];self.assertEqual(t['amount'],-10000);self.assertEqual(t['note'],'Original note');self.assertEqual(len(t['splits']),4)
        self.assertEqual(self.report()['summary']['expense'],9500)
        self.assertEqual({x['name']:x['amount'] for x in self.report()['categories']},{'Groceries':5000,'Shopping':2500,'Dining & Drinks':2000})
        ws=self.client.get('/api/workspace').json();self.assertEqual(ws['summary']['expense'],9500);self.assertIn('Software & Tech',ws['labels']['categories']);self.assertIn('work',ws['labels']['tags'])
        self.assertEqual(self.client.get('/api/transactions/page?category=Groceries').json()['total'],1)
        self.assertEqual(self.client.get('/api/transactions/page?excluded=budget').json()['total'],1)
        self.assertEqual(self.client.get('/api/transactions/page?q=part%20note').json()['total'],1)
        rows=list(csv.DictReader(io.StringIO(self.client.get('/api/export').text)));self.assertEqual(len(rows),1);self.assertEqual(sum(p['amount'] for p in json.loads(rows[0]['splits'])),-10000)
        with m.db() as c:audit=c.execute('SELECT MAX(id) FROM audit').fetchone()[0]
        self.assertEqual(self.client.post(f'/api/audit/{audit}/undo',json={}).status_code,200)
        self.assertEqual(self.report()['summary']['expense'],10000);self.assertEqual(self.txs()[0]['splits'],[])

    def test_invalid_splits_do_not_write_and_bank_amount_change_flags_stale(self):
        id=self.tx();self.assertEqual(self.split(id,[{'amount':-300,'category':'Shopping'},{'amount':-500,'category':'Groceries'}]).status_code,422)
        self.assertEqual(self.split(id,[{'amount':100,'category':'Shopping'},{'amount':-10100,'category':'Groceries'}]).status_code,422)
        self.assertEqual(self.split(id,[{'amount':-10000,'category':'Shopping'}]).status_code,422)
        self.assertEqual(self.split(id,amount=-10001).status_code,409)
        self.assertEqual(self.split(id).status_code,200)
        with m.db() as c:c.execute('UPDATE transactions SET amount=-11000 WHERE id=?',(id,))
        t=self.txs()[0];self.assertTrue(t['split_stale']);self.assertEqual(len(t['splits']),4);self.assertEqual(self.report()['summary']['expense'],11000)
        self.assertEqual(self.split(id,[],amount=-11000).status_code,200);self.assertEqual(self.txs()[0]['splits'],[])

    def test_all_transfer_split_excluded_from_register(self):
        id=self.tx();parts=[{'amount':-5000,'category':'Internal transfer'},{'amount':-5000,'category':'Internal Transfers'}]
        self.assertEqual(self.split(id,parts).status_code,200)
        self.assertEqual(self.report()['summary']['expense'],0)
        self.assertEqual(self.client.get('/api/transactions/page').json()['total'],0)
        self.assertEqual(self.client.get('/api/transactions/page?transfers=true').json()['total'],1)

    def test_split_auth(self):
        m.LIVE=True
        self.assertEqual(self.split(1).status_code,401)
