import base64, io, json, tempfile, unittest, zipfile
from datetime import date, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
import app as m
import planning as p
import planning_ods as ods

START=(date.today()-timedelta(days=28)).isoformat()
NEXT=(date.today()-timedelta(days=14)).isoformat()

class PlanningTests(unittest.TestCase):
    def plan_transfer(self,aid=2,amount=2500):
        self.client.post(self.url('/item'),json=dict(name='Set aside',kind='contribution',account=aid,category='Savings',amount=amount,confirmed=True)).raise_for_status()
    def bank_leg(self,account,n,days=0,category='Internal Transfer'):
        tx=self.insert(n,account,category,(date.fromisoformat(START)+timedelta(days=days)).isoformat())
        with m.db() as c:c.execute("UPDATE transactions SET external_key='plaid:test:'||id WHERE id=?",(tx,))
        return tx
    def test_auto_match_and_dismiss(self):
        self.plan_transfer(amount=2000)
        self.plan_transfer(amount=500)
        debit=self.bank_leg(1,-2500,category='Uncategorized')
        with m.db() as c:c.execute("UPDATE transactions SET merchant='Transfer To Checking' WHERE id=?",(debit,))
        self.assertEqual(self.get()['tasks'][0]['status'],'debit')
        credit=self.bank_leg(2,2500,3)
        d=self.get()
        task=d['tasks'][0]
        self.assertTrue(task['complete'])
        self.assertEqual([r['id'] for r in task['evidence']],[debit,credit])
        self.assertEqual(d['totals']['direct_spending'],0)
        self.assertTrue(all(a['projected']==a['balance'] for a in d['accounts']))
        for value,status in [(False,'dismissed'),(True,'verified')]:
            self.client.put(self.url('/task/'+task['key']),json=dict(complete=value,signature=task['signature'])).raise_for_status()
            self.assertEqual(self.get()['tasks'][0]['status'],status)
        self.plan_transfer(amount=500)
        self.assertTrue(self.get()['tasks'][0]['changed'])
    def test_ambiguous_records(self):
        self.plan_transfer()
        self.bank_leg(1,-2500)
        self.bank_leg(2,2500,14)
        self.bank_leg(2,2500,category='Salary')
        self.bank_leg(4,2500)
        self.insert(2500,2,'Internal Transfer')
        self.assertEqual(self.get()['tasks'][0]['status'],'debit')
        self.bank_leg(2,2500,5)
        self.assertEqual(self.get()['tasks'][0]['status'],'review')
        self.bank_leg(2,2500)
        self.assertFalse(self.get()['tasks'][0]['complete'])
    def test_shared_debit(self):
        for aid in (2,4):
            self.plan_transfer(aid)
            self.bank_leg(aid,2500)
        self.bank_leg(1,-2500)
        self.assertEqual([t['status'] for t in self.get()['tasks']],['review','review'])
    def test_removed_record_and_snapshot(self):
        self.plan_transfer()
        self.bank_leg(1,-2500)
        tx=self.bank_leg(2,2500)
        self.client.post(self.url('/close'),json={'confirm':True}).raise_for_status()
        with m.db() as c:c.execute('INSERT INTO plaid_removed VALUES(?)',(tx,))
        self.assertTrue(self.get()['tasks'][0]['complete'])
        self.client.post(self.url('/reopen'),json={'confirm':True}).raise_for_status()
        self.assertFalse(self.get()['tasks'][0]['complete'])
    def test_icon_assets(self):
        for icon in self.client.get('/static/folio.webmanifest').json()['icons']:
            data=self.client.get(icon['src']).content
            self.assertEqual(data[:8],b'\x89PNG\r\n\x1a\n')
            self.assertEqual(int.from_bytes(data[16:20],'big'),int(icon['sizes'].split('x')[0]))
        self.assertEqual(self.client.get('/apple-touch-icon.png').content,self.client.get('/static/folio-icon-180.png').content)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for key in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,key,getattr(m,key))
        m.DB=Path(tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.client=TestClient(m.app)
        with m.db() as c:
            c.executemany('INSERT INTO accounts(id,name,kind,balance) VALUES(?,?,?,?)',[(1,'Checking','cash',100000),(2,'Bill account','cash',50000),(3,'Card','credit',-40000),(4,'Savings','cash',50000),(5,'Loan','liability',-100000)])
        self.config={'start':START,'paycheck':100000,'source':1,'clearing':2,'lookback':28}
        self.assertEqual(self.client.post('/api/planning/period',json=self.config).status_code,200)
    def url(self,suffix='',start=START):return '/api/planning/period/'+start+suffix
    def insert(self,amount=-10000,account=3,category='Groceries',posted=START):
        with m.db() as c:return c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category) VALUES(?,?,?,?,?)',(account,posted,'Sample store',amount,category)).lastrowid
    def funding(self,id,parts,start=START):
        with m.db() as c:f=p.fingerprint(p.tx(c,id))
        return self.client.put(self.url('/fund/'+str(id),start),json={'fingerprint':f,'parts':parts})
    def get(self,start=START):return self.client.get(self.url(start=start)).json()
    def test_early_paycheck_exclusive(self):
        early=(date.fromisoformat(NEXT)-timedelta(days=3)).isoformat()
        tx=self.insert(12345,1,'Income',early)
        self.insert(999,1,'Income',(date.fromisoformat(NEXT)-timedelta(days=4)).isoformat())
        self.client.post('/api/planning/period',json=dict(self.config,start=NEXT)).raise_for_status()
        d=self.get(NEXT)
        self.assertEqual([r['id'] for r in d['payroll_candidates']],[tx])
        body=dict(id=tx,amount=12345)
        self.client.put(self.url('/deposit',NEXT),json=body).raise_for_status()
        d=self.get(NEXT)
        self.assertEqual(d['selected_deposit'],tx)
        self.assertEqual(d['end'],(date.fromisoformat(NEXT)+timedelta(days=13)).isoformat())
        self.assertEqual(self.client.put(self.url('/deposit'),json=body).status_code,409)
        self.client.request('DELETE',self.url('/deposit',NEXT),json={}).raise_for_status()
        self.client.put(self.url('/deposit'),json=body).raise_for_status()

    def test_checklist_and_budget_removal(self):
        self.client.put(self.url('/budget'),json=dict(category='A & B',amount=123)).raise_for_status()
        self.client.request('DELETE',self.url('/budget'),params=dict(category='A & B'),json={}).raise_for_status()
        self.assertEqual(self.get()['budgets'],[])
        def add(n):
            self.client.post(self.url('/item'),json=dict(name='Bill',kind='bill',account=2,category='Utilities',amount=n,confirmed=True)).raise_for_status()
        add(270000)
        add(1907)
        route,*bills=self.get()['tasks']
        self.assertEqual((route['source'],route['destination'],route['amount'],len(bills)),(1,2,271907,2))
        url=self.url('/task/'+route['key'])
        body=dict(signature=route['signature'],complete=True)
        self.client.put(url,json=body).raise_for_status()
        self.assertTrue(self.get()['tasks'][0]['complete'])
        add(100)
        self.assertTrue(self.get()['tasks'][0]['changed'])
        self.assertFalse(self.get()['tasks'][0]['complete'])
        self.assertEqual(self.client.put(url,json=body).status_code,409)

    def test_checklist_toggle_with_unconfirmed_bill(self):
        self.client.post(self.url('/item'),json=dict(name='Test',kind='bill',account=2,amount=100,confirmed=False)).raise_for_status()
        d=self.get()
        self.assertTrue(d['issues'])
        task=d['tasks'][0]
        for complete in (True,False):
            self.client.put(self.url('/task/'+task['key']),json=dict(signature=task['signature'],complete=complete)).raise_for_status()
            self.assertEqual(self.get()['tasks'][0]['complete'],complete)
        self.assertEqual(self.client.post(self.url('/close'),json={'confirm':True}).status_code,409)

    def test_autopay_keeps_funding_and_copies(self):
        bill=dict(name='Power',kind='bill',account=2,category='Utilities',amount=7000,confirmed=True,autopay=True)
        savings=dict(bill,name='Reserve',kind='contribution',amount=3000)
        for item in (bill,savings):
            self.client.post(self.url('/item'),json=item).raise_for_status()
        d=self.get()
        self.assertEqual(d['totals']['planned'],10000)
        self.assertEqual([(t['kind'],t['amount']) for t in d['tasks']],[('Transfer',7000)])
        self.assertEqual(next(a['projected'] for a in d['accounts'] if a['id']==2),53000)
        self.client.post('/api/planning/period',json=dict(self.config,start=NEXT,copy_from=START)).raise_for_status()
        self.assertEqual([i['autopay'] for i in self.get(NEXT)['items']],[1,1])
        key=next(i['id'] for i in d['items'] if i['kind']=='bill')
        self.client.put(self.url('/item/'+str(key)),json=dict(bill,autopay=False)).raise_for_status()
        self.assertEqual([t['kind'] for t in self.get()['tasks']],['Transfer','Bill'])

    def test_cent_conservation_and_account_projection(self):
        tx=self.insert();self.insert(-2000,1);self.insert(-50000,1,'Savings Transfer')
        self.assertEqual(self.funding(tx,[{'part':0,'account':1,'amount':6000},{'part':0,'account':4,'amount':4000}]).status_code,200)
        self.assertEqual(self.client.post(self.url('/item'),json=dict(name='Future bill',kind='bill',account=2,category='Utilities',amount=8000,confirmed=True)).status_code,200)
        self.client.put(self.url('/budget'),json={'category':'Groceries','amount':10000})
        d=self.get();self.assertEqual(d['totals'],dict(paycheck=100000,planned=8000,debit_allocated=6000,direct_spending=2000,remaining=84000,card_charges=10000));self.assertEqual(d['budgets'][0]['actual'],8000)
        self.assertEqual({a['id']:a['projected'] for a in d['accounts']},{1:86000,2:50000,3:-30000,4:46000,5:-100000})
        self.assertEqual(sum(x['amount'] for x in d['moves'] if x['to']==3),10000)
        with m.db() as c:self.assertEqual(c.execute('SELECT amount FROM transactions WHERE id=?',(tx,)).fetchone()[0],-10000)
    def test_split_funding_and_stale_change(self):
        tx=self.insert();self.client.put('/api/transactions/'+str(tx)+'/splits',json={'expected_amount':-10000,'parts':[{'amount':-6000,'category':'Groceries'},{'amount':-4000,'category':'Shopping'}]})
        bad=[{'part':0,'account':1,'amount':5000},{'part':1,'account':4,'amount':5000}];self.assertEqual(self.funding(tx,bad).status_code,422)
        good=[{'part':0,'account':1,'amount':4000},{'part':0,'account':4,'amount':2000},{'part':1,'account':4,'amount':4000}];self.assertEqual(self.funding(tx,good).status_code,200)
        self.client.put(self.url('/budget'),json={'category':'Groceries','amount':5000});self.assertEqual(self.get()['budgets'][0]['actual'],4000)
        with m.db() as c:c.execute('UPDATE transactions SET amount=-11000 WHERE id=?',(tx,))
        self.assertTrue(self.get()['assignments'][0]['stale']);self.assertEqual(self.get()['moves'],[]);self.assertEqual(self.client.post(self.url('/close'),json={'confirm':True}).status_code,409)
    def test_unique_period_and_copy(self):
        tx=self.insert();self.assertEqual(self.funding(tx,[{'part':0,'account':1,'amount':10000}]).status_code,200)
        self.assertEqual(self.client.post('/api/planning/period',json={**self.config,'start':(date.fromisoformat(START)+timedelta(days=1)).isoformat()}).status_code,409)
        self.client.post(self.url('/item'),json=dict(name='Contribution',kind='contribution',account=4,amount=2000,confirmed=True))
        self.assertEqual(self.client.post('/api/planning/period',json={**self.config,'start':NEXT,'copy_from':START}).status_code,200)
        self.assertEqual(self.funding(tx,[{'part':0,'account':4,'amount':10000}],NEXT).status_code,409)
        d=self.get(NEXT);self.assertFalse(d['items'][0]['confirmed']);self.assertEqual(d['assignments'],[])
    def test_close_snapshot_reopen_and_confirmation(self):
        tx=self.insert();self.funding(tx,[{'part':0,'account':1,'amount':10000}]);self.assertEqual(self.client.post(self.url('/close'),json={'confirm':False}).status_code,422);self.assertEqual(self.client.post(self.url('/close'),json={'confirm':True}).status_code,200)
        with m.db() as c:c.execute('UPDATE accounts SET balance=90000 WHERE id=1');c.execute('INSERT INTO plaid_removed VALUES(?)',(tx,))
        d=self.get();self.assertTrue(d['archived_snapshot']);self.assertEqual(next(a for a in d['accounts'] if a['id']==1)['balance'],100000);self.assertEqual(self.client.request('DELETE',self.url('/fund/'+str(tx)),json={}).status_code,409)
        self.assertEqual(self.client.post(self.url('/reopen'),json={'confirm':True}).status_code,200);self.assertTrue(self.get()['assignments'][0]['stale'])
    def test_refund_and_payment_routes(self):
        tx=self.insert();refund=self.insert(2000);self.funding(tx,[{'part':0,'account':1,'amount':10000}]);self.funding(refund,[{'part':0,'account':1,'amount':-2000}]);self.client.put(self.url('/route'),json={'card':3,'payer':1});d=self.get();self.assertEqual(d['cards']['3'],8000);self.assertEqual(d['moves'],[{'from':1,'to':3,'amount':8000,'reason':'Pay selected charges on Card'}]);self.assertEqual(d['issues'],[])
        transfer=self.insert(category='Credit Card Payment');self.assertEqual(self.funding(transfer,[{'part':0,'account':1,'amount':10000}]).status_code,409)
    def test_reimbursements_goals_debt(self):
        body=dict(person='Example person',description='Shared expense',account=4,expected=5000,received=1000);self.assertEqual(self.client.post(self.url('/reimbursement'),json=body).status_code,200);self.assertEqual(self.client.post(self.url('/reimbursement'),json={**body,'received':6000}).status_code,422);self.assertEqual(self.get()['reimbursements'][0]['received'],1000);self.assertEqual(self.get()['totals']['remaining'],100000)
        self.client.put('/api/planning/goal',json={'account':4,'target':100000,'contribution':5000});self.client.put('/api/planning/debt',json={'account':5,'apr_bps':0,'payment':10000});d=self.client.get('/api/planning').json();self.assertEqual(d['goals'][0]['balance'],50000);self.assertEqual(d['debts'][0]['months'],10);self.assertEqual(p.payoff(-100000,1200,1000)['months'],None)
    def test_ods_archive_and_template(self):
        data=fixture();body={'data':base64.b64encode(data).decode(),'year':2024};d=self.client.post('/api/planning/ods/preview',json=body).json();r=d['records'][0];self.assertEqual(r['allocated'],3000);self.assertEqual(len(r['plan_lines']),2);self.assertEqual(r['budget_lines'][0]['amount'],10000)
        self.assertEqual(self.client.get('/api/planning').json()['history'],[])
        body.update(digest=d['digest'],starts=['2024-01-05']);self.assertEqual(self.client.post('/api/planning/ods/import',json=body).json()['added'],1);self.assertEqual(self.client.post('/api/planning/ods/import',json=body).json()['added'],0)
        self.assertEqual(self.client.post(self.url('/seed-budget'),json={'start':'2024-01-05'}).json()['added'],1)
        self.assertEqual(self.client.post(self.url('/seed-plan'),json={'start':'2024-01-05','lines':[{'key':r['plan_lines'][0]['key'],'account':2}]}).json()['added'],1)
        d=self.get();self.assertEqual(d['budgets'][0]['amount'],10000);self.assertEqual(d['items'][0]['confirmed'],0)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],0)
    def test_bulk_funding_is_atomic_and_discard_preserves_bank_records(self):
        a=self.insert();b=self.insert(2000)
        candidates=self.get()['candidates'];keys={r['id']:r['fingerprint'] for r in candidates}
        selected=[{'id':a,'fingerprint':keys[a]},{'id':b,'fingerprint':'0'*64}]
        self.assertEqual(self.client.post(self.url('/bulk-fund'),json={'account':4,'selected':selected}).status_code,409)
        self.assertEqual(self.get()['assignments'],[])
        selected[1]['fingerprint']=keys[b]
        self.assertEqual(self.client.post(self.url('/bulk-fund'),json={'account':4,'selected':selected}).json()['assigned'],2)
        self.assertEqual(self.get()['cards']['3'],8000)
        self.assertEqual(self.client.post(self.url('/bulk-fund'),json={'account':4,'selected':selected}).status_code,409)
        self.assertEqual(self.client.post(self.url('/discard'),json={'confirm':True}).status_code,200)
        with m.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],2)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM pp_funding').fetchone()[0],0)
            self.assertTrue(c.execute("SELECT 1 FROM pp_audit WHERE action='Discard draft'").fetchone())
    def test_tag_hints_are_suggestions_and_planned_budget(self):
        a=self.insert()
        with m.db() as c:c.execute("UPDATE transactions SET tags='Savings' WHERE id=?",(a,))
        r=self.get()['candidates'][0];self.assertEqual(r['suggested_source'],4);self.assertEqual(r['suggestion_reason'],'Matching account tag')
        self.assertEqual(self.get()['assignments'],[])
        self.client.post(self.url('/item'),json=dict(name='Future bill',kind='bill',account=2,category='Groceries',amount=3000,confirmed=False))
        self.client.put(self.url('/budget'),json={'category':'Groceries','amount':10000})
        d=self.get();self.assertEqual(d['budgets'][0]['remaining_after_plan'],7000);self.assertEqual(d['buckets'],{'to_bills':3000,'to_other':0,'already_spent':0})
        self.assertEqual(self.client.post(self.url('/close'),json={'confirm':True}).status_code,409)
    def test_ods_invalid_and_auth(self):
        self.assertEqual(self.client.post('/api/planning/ods/preview',json={'data':'bad','year':2024}).status_code,422)
        self.assertEqual(self.client.get('/Planning/').status_code,200)
        self.assertEqual(self.client.post('/api/planning/period',json=self.config,headers={'Origin':'https://invalid.example'}).status_code,403)


def fixture():
    def cell(value):
        if isinstance(value,int):return f'<table:table-cell office:value-type="float" office:value="{value}"/>'
        return f'<table:table-cell><text:p>{value}</text:p></table:table-cell>'
    cells={(1,10):'Debit Budget',(3,1):'To Bills',(3,5):'To Other',(3,10):'Groceries',(3,11):100,(3,12):40,(4,3):20,(4,7):10,(4,9):30,(5,1):'Example bill',(5,2):'Utilities',(5,3):20,(7,5):'Example savings',(7,7):10,(21,10):'Total',(21,11):100,(21,12):40,(22,12):60}
    table=''.join('<table:table-row>'+''.join(cell(cells.get((r,c),'')) for c in range(1,15))+'</table:table-row>' for r in range(1,23));xml=f'<office:document-content xmlns:office="{ods.O[1:-1]}" xmlns:table="{ods.T[1:-1]}" xmlns:text="{ods.X[1:-1]}"><office:body><office:spreadsheet><table:table table:name="Jan 5 - Jan 18">{table}</table:table></office:spreadsheet></office:body></office:document-content>'
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:z.writestr('mimetype','application/vnd.oasis.opendocument.spreadsheet');z.writestr('content.xml',xml)
    return b.getvalue()

if __name__=='__main__':unittest.main()
