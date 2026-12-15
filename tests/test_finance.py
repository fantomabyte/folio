import tempfile, unittest
from datetime import date, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
import app as m
import finance as f


class FinanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for k in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,k,getattr(m,k))
        m.DB=Path(self.tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False
        m.init();self.client=TestClient(m.app);self.today=date.today();self.month=self.today.isoformat()[:7]
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Cash','cash',100000),(2,'Card','credit',-20000)")

    def tx(self,c,merchant,amount,category='Uncategorized',ignored='',posted=None,note='',tags=''):
        return c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,ignored,note,tags) VALUES(1,?,?,?,?,?,?,?)',((posted or self.today).isoformat(),merchant,amount,category,ignored,note,tags)).lastrowid

    def get(self):
        r=self.client.get('/api/finance',params={'month':self.month});self.assertEqual(r.status_code,200);return r.json()

    def post(self,path,body):return self.client.post('/api/finance/'+path,json=body)

    def test_budget_and_reports_exclude_transfers_removed_and_ignored(self):
        with m.db() as c:
            self.tx(c,'Market',-1200,'Groceries');self.tx(c,'Market',-300,'Groceries');self.tx(c,'Market',-900,'Groceries','budget');self.tx(c,'Hidden',-100,'Shopping','everything');self.tx(c,'Transfer',-80000,'Internal Transfers');self.tx(c,'Payroll',10000,'Income');self.tx(c,'Refund',200,'Groceries')
            i=self.tx(c,'Removed',-9000,'Groceries');c.execute('INSERT INTO plaid_removed VALUES(?)',(i,))
        self.assertEqual(self.post('budget',{'category':'Groceries','amount':2000}).status_code,200)
        d=self.get();self.assertEqual(d['summary'],{'income':10200,'expense':1500});self.assertEqual(d['budgets'][0]['remaining'],500);self.assertEqual(d['merchants'][0],{'name':'Market','amount':1500})
        self.assertEqual(self.post('budget',{'category':'Groceries','amount':1000}).status_code,200);self.assertEqual(self.get()['budgets'][0]['remaining'],-500)
        self.assertEqual(self.client.request('DELETE','/api/finance/budget',params={'category':'Groceries'},json={}).status_code,200);self.assertEqual(self.get()['budgets'],[])

    def test_budget_validation(self):
        for body in ({'category':'Internal Transfers','amount':100},{'category':'Shopping','amount':0},{'category':' ','amount':100}):self.assertEqual(self.post('budget',body).status_code,422)
        self.assertEqual(self.client.get('/api/finance?month=2026-99').status_code,422)
        self.assertEqual(self.client.get('/api/finance?days=91').status_code,422)

    def test_schedule_month_end_and_paid(self):
        self.assertEqual(f.schedule(date(2024,1,31),'monthly',date(2024,1,1),date(2024,4,30)),[date(2024,1,31),date(2024,2,29),date(2024,3,31),date(2024,4,30)])
        self.assertEqual(f.schedule(date(2024,1,31),'monthly',date(2024,1,1),date(2024,2,29),True),[date(2024,2,29)])
        self.assertEqual(f.schedule(date(2024,1,1),'one-time',date(2024,1,1),date(2024,2,29),True),[])

    def test_recurring_detection_is_conservative(self):
        day=date(2026,12,12)
        def row(name,d,amt,aid=1):return dict(merchant=name,posted=d.isoformat(),amount=amt,account_id=aid)
        rows=[row('Stream',day-timedelta(days=n),-1299) for n in (60,30,0)]+[row('Payroll',day-timedelta(days=n),200000) for n in (28,14,0)]+[row('Store',day,-100) for n in (1,2,3)]+[row('Old',day-timedelta(days=n),-999) for n in (180,150,120)]
        result=f.recurring_candidates(rows,day);self.assertEqual({x['name']:x['kind'] for x in result},{'Stream':'subscription candidate','Payroll':'income'})
        self.assertEqual(f.recurring_candidates([row('Stream',day-timedelta(days=n),-100,aid=i) for i,n in enumerate((60,30,0))],day),[])

    def test_forecast_and_overdue(self):
        with m.db() as c:
            c.execute('INSERT INTO bills(name,amount,due,cadence,paid) VALUES(?,?,?,?,?)',('One-time bill',5000,(self.today+timedelta(days=5)).isoformat(),'one-time',0))
            c.execute('INSERT INTO bills(name,amount,due,cadence,paid) VALUES(?,?,?,?,?)',('Overdue bill',2000,(self.today-timedelta(days=1)).isoformat(),'one-time',0))
            c.execute('INSERT INTO bills(name,amount,due,cadence,paid) VALUES(?,?,?,?,?)',('Paid',9000,self.today.isoformat(),'one-time',1))
        base=dict(name='Subscription',amount=-1000,next_due=self.today.isoformat(),cadence='annual',kind='subscription',forecast=False)
        self.assertEqual(self.post('recurring',base).status_code,200)
        self.assertEqual(self.post('recurring',{**base,'name':'Pay','amount':20000,'kind':'income','forecast':True}).status_code,200)
        d=self.get();self.assertEqual(d['forecast'],dict(cash=100000,income=20000,expense=5000,overdue=2000,projected=113000));self.assertEqual(len(d['events']),3);self.assertEqual(len(d['overdue']),1)
        self.assertEqual(self.post('recurring',{**base,'amount':100}).status_code,422)

    def test_rules_only_new_pristine_metadata_and_first_match(self):
        rule=dict(merchant=' Example ',direction='expense',category='Shopping',tags='work, work, home',ignored='budget')
        with m.db() as c:
            a=self.tx(c,'EXAMPLE',-100);b=self.tx(c,'Example',-100,'Groceries');d=self.tx(c,'Example',-100,note='Keep');e=self.tx(c,'Example',100);q=self.tx(c,'Example store',-100)
        self.assertEqual(self.post('rule/preview',rule).json(),{'historical_matches':1,'historical_changes':0})
        self.assertEqual(self.post('rule',rule).status_code,200);self.assertEqual(self.post('rule',{**rule,'category':'Other'}).status_code,200)
        with m.db() as c:
            self.assertEqual(c.execute('SELECT category FROM transactions WHERE id=?',(a,)).fetchone()[0],'Uncategorized')
            self.assertTrue(f.apply_new_rule(c,a));self.assertFalse(f.apply_new_rule(c,a))
            for i in (b,d,e,q):self.assertFalse(f.apply_new_rule(c,i))
            self.assertEqual(tuple(c.execute('SELECT category,tags,ignored FROM transactions WHERE id=?',(a,)).fetchone()),('Shopping','work, home','budget'))
            audit=c.execute('SELECT id FROM audit').fetchone()[0]
        self.assertEqual(self.client.post(f'/api/audit/{audit}/undo',json={}).status_code,200)
        with m.db() as c:self.assertEqual(c.execute('SELECT category FROM transactions WHERE id=?',(a,)).fetchone()[0],'Uncategorized')

    def test_snapshot_same_day_and_property(self):
        p=dict(address='Synthetic property',value=1000000,as_of=self.today.isoformat(),source='Manual estimate')
        self.assertEqual(self.client.post('/api/property',json=p).status_code,200)
        self.assertEqual(self.post('snapshot',{}).json()['snapshot']['total'],1080000)
        with m.db() as c:c.execute('UPDATE accounts SET balance=120000 WHERE id=1')
        self.assertEqual(self.post('snapshot',{}).json()['snapshot']['total'],1100000)
        self.assertEqual(len(self.get()['snapshots']),1)

    def test_auth_routes_and_isolation(self):
        for path in ('Budgets','Recurring','Reports','Rules'):self.assertEqual(self.client.get('/'+path+'/').status_code,200)
        m.LIVE=True
        self.assertEqual(self.client.get('/api/finance').status_code,401)
        self.assertEqual(self.post('snapshot',{}).status_code,401)

    def test_trend_and_previous_month(self):
        first=f.month_start(self.month);previous=f.shift_month(first,-1)
        with m.db() as c:
            self.tx(c,'Last month',-3000,'Shopping',posted=previous)
            self.tx(c,'Now',-1000,'Shopping');self.tx(c,'Future',-5000,'Shopping',posted=self.today+timedelta(days=1))
        d=self.get();self.assertEqual(d['previous']['expense'],3000);self.assertEqual(d['trend'][-1]['expense'],1000);self.assertEqual(d['trend'][-2]['expense'],3000)
