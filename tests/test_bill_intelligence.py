import tempfile, unittest
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as m
import bill_intelligence as b

class BillTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for k in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,k,getattr(m,k))
        m.DB=Path(tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.client=TestClient(m.app)
        self.start=date.today().isoformat();self.due=(date.today()+timedelta(days=2)).isoformat()
        with m.db() as c:c.executemany('INSERT INTO accounts(id,name,kind,balance) VALUES(?,?,?,?)',[(1,'Checking','cash',100000),(2,'Bill account','cash',50000),(3,'Card','credit',-40000)])
        self.client.post('/api/planning/period',json={'start':self.start,'paycheck':100000,'source':1,'clearing':2})
        self.item=self.client.post('/api/planning/period/'+self.start+'/item',json={'name':'Power','kind':'bill','category':'Utilities','account':2,'amount':10000,'confirmed':False}).json()['id']
    def evidence(self,**kw):
        r=dict(id='e1',source='proton',sender='billing@example.com',amount=12345,due=self.due,received=self.start,account=None,detail='explicit total and due date');r.update(kw)
        with m.db() as c:b.store(c,r)
        return r
    def test_parse_both_formats_and_conflicts(self):
        self.assertEqual(b.extract(['Total amount due: $123.45','Payment due date: '+self.due])[:2],(12345,self.due))
        self.assertIsNone(b.extract(['Amount due: $1.00; Amount due: $2.00'])[0]);self.assertIsNone(b.extract(['Subtotal $1.00'])[0]);self.assertIsNone(b.extract(['Minimum payment due: $25.00'])[0])
        raw=b'From: billing@example.com\r\nContent-Type: text/html\r\n\r\n<div>Amount due:</div><div>$123.45</div><div>Due date: 12/31/2026</div>'
        self.assertEqual(b.parse_mime(raw),('billing@example.com',(12345,'2026-12-31','explicit total and due date')))
    def test_preview_does_not_write(self):
        r=dict(id='x',source='proton',sender='billing@example.com',amount=100,due=self.due,received=self.start,account=None,detail='test')
        with patch.object(b,'proton_messages',return_value=iter([r])):self.assertEqual(b.sync_email(m.db,'proton',preview=True)['complete'],1)
        with m.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM bi_evidence').fetchone()[0],0)
    def test_prefill_and_confirm_only_once(self):
        self.evidence();self.client.post('/api/bill-intelligence/vendor',json={'sender':'billing@example.com','name':'Power','auto':True})
        with m.db() as c:b.auto_apply(c);self.assertEqual(tuple(c.execute('SELECT amount,confirmed FROM pp_item').fetchone()),(12345,0))
        r=self.client.post('/api/bill-intelligence/apply',json={'evidence':'e1','item':self.item,'confirm':True});self.assertEqual(r.status_code,200)
        with m.db() as c:self.assertEqual(tuple(c.execute('SELECT amount,confirmed FROM pp_item').fetchone()),(12345,1))
        d=self.client.get('/api/planning/period/'+self.start).json();self.assertEqual(d['totals']['remaining'],87655)
        self.assertEqual(self.client.post('/api/bill-intelligence/apply',json={'evidence':'e1','item':self.item,'confirm':True}).status_code,409)
    def test_conflict_and_closed_period(self):
        self.evidence();self.evidence(id='e2',amount=9999);self.client.post('/api/bill-intelligence/vendor',json={'sender':'billing@example.com','name':'Power','auto':True})
        with m.db() as c:b.auto_apply(c);self.assertEqual(c.execute('SELECT amount FROM pp_item').fetchone()[0],10000);c.execute('UPDATE pp_period SET closed=?',(self.start,))
        self.assertEqual(self.client.post('/api/bill-intelligence/apply',json={'evidence':'e1','item':self.item,'confirm':True}).status_code,409)
    def test_liabilities_statement_not_unpaid(self):
        data={'liabilities':{'credit':[{'account_id':'p','last_statement_balance':123.45,'minimum_payment_amount':25,'next_payment_due_date':self.due}]}}
        records=list(b.liability_records(data,{'p':3}));self.assertEqual(records[0]['minimum'],2500)
        with m.db() as c:b.store(c,records[0])
        self.assertEqual(self.client.post('/api/bill-intelligence/apply',json={'evidence':records[0]['id'],'item':self.item,'confirm':True}).status_code,409)
    def test_queue_and_reconciliation(self):
        with m.db() as c:c.execute('UPDATE pp_item SET confirmed=1')
        q=dict(period=self.start,index=0,bill=False,src=1,dst=2,name='Power',amount=10000)
        self.assertEqual(self.client.post('/api/bill-intelligence/queue',json={**q,'dst':3}).status_code,409)
        self.assertEqual(self.client.post('/api/bill-intelligence/queue',json=q).status_code,200);self.assertEqual(self.client.post('/api/bill-intelligence/queue',json=q).status_code,409)
        d=self.client.get('/api/bill-intelligence').json();pid=d['payments'][0]['id'];self.assertEqual(self.client.post('/api/bill-intelligence/payment',json={'id':pid,'action':'initiate'}).status_code,200)
        with m.db() as c:
            c.executemany('INSERT INTO transactions(account_id,posted,merchant,amount,external_key) VALUES(?,?,?,?,?)',[(1,self.start,'Transfer',-10000,'plaid:test:a'),(2,self.start,'Transfer',10000,'plaid:test:b')])
            c.execute('UPDATE bi_payment SET initiated=? WHERE id=?',(self.start,pid))
        match=self.client.get('/api/bill-intelligence').json()['matches'][0];self.assertEqual(self.client.post('/api/bill-intelligence/payment',json={'id':pid,'action':'verify','debit':match['debit'],'credit':match['credit']}).status_code,200)
        self.assertEqual(self.client.get('/api/bill-intelligence').json()['payments'][0]['state'],'verified')
    def test_fresh_mapped_loan_confirmation(self):
        with m.db() as c:c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(4,'Mortgage','liability',-100000)")
        self.assertEqual(self.client.post('/api/bill-intelligence/liability-map',json={'account':4,'name':'Power','auto':True}).status_code,200)
        record=list(b.liability_records({'liabilities':{'mortgage':[{'account_id':'m','next_monthly_payment':125.0,'next_payment_due_date':self.due}]}},{'m':4}))[0]
        with m.db() as c:
            b.store(c,record);b.auto_liability(c,record)
            self.assertEqual(tuple(c.execute('SELECT amount,confirmed FROM pp_item').fetchone()),(12500,1))
    def test_create_bill_from_verified_evidence(self):
        self.evidence();body={'evidence':'e1','period':self.start,'name':'Water','category':'Utilities','account':2,'confirm':True}
        self.assertEqual(self.client.post('/api/bill-intelligence/create-bill',json={**body,'confirm':False}).status_code,422)
        self.assertEqual(self.client.post('/api/bill-intelligence/create-bill',json={**body,'name':' power '}).status_code,409)
        res=self.client.post('/api/bill-intelligence/create-bill',json=body);self.assertEqual(res.status_code,200)
        with m.db() as c:
            self.assertEqual(tuple(c.execute('SELECT name,amount,confirmed,account FROM pp_item WHERE id=?',(res.json()['id'],)).fetchone()),('Water',12345,1,2))
            self.assertEqual(c.execute("SELECT status FROM bi_evidence WHERE id='e1'").fetchone()[0],'applied')
        self.assertEqual(self.client.post('/api/bill-intelligence/create-bill',json={**body,'name':'Duplicate'}).status_code,409)
        with m.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM pp_item').fetchone()[0],2)
    def test_create_bill_invalid_evidence_rolls_back(self):
        self.evidence(due=(date.today()+timedelta(days=30)).isoformat())
        body={'evidence':'e1','period':self.start,'name':'Water','category':'Utilities','account':2,'confirm':True}
        self.assertEqual(self.client.post('/api/bill-intelligence/create-bill',json=body).status_code,409)
        self.evidence(id='e2',source='plaid',detail='Statement balance, not unpaid amount')
        self.assertEqual(self.client.post('/api/bill-intelligence/create-bill',json={**body,'evidence':'e2'}).status_code,409)
        with m.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM pp_item').fetchone()[0],1)
    def test_live_sync_gate(self):
        self.assertEqual(self.client.post('/api/bill-intelligence/sync',json={'source':'plaid','enabled':True,'confirm_trial':True}).status_code,422)
        self.assertEqual(self.client.get('/Payments/').status_code,200)
