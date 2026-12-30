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
    def test_insight_periods(self):
        with m.db() as c:
            for day,amount in [('2024-01-12',-500),('2024-01-29',-800),('2024-02-12',-600)]:
                self.tx(c,'Gym',amount,'Fitness',posted=date.fromisoformat(day))
            self.tx(c,'Move',-200,'Internal Transfer',posted=date(2024,2,12))
        d=self.client.get('/api/insights?day=2024-02-12&span=3').json()
        self.assertEqual(d['previous']['expense'],500)
        self.assertEqual(d['current']['expense'],600)
        self.assertEqual([r['amount'] for r in d['trend']],[0,1300,600])
        self.assertEqual(self.client.get('/api/insights?day=2024-02-29').json()['previous']['expense'],1300)

    def test_insight_largest_expenses_group_included_split_parts(self):
        day=date(2026,12,15)
        with m.db() as c:
            tx=self.tx(c,'Split purchase',-16000,posted=day)
            second=self.tx(c,'Other purchase',-9000,'Shopping',posted=day)
            self.tx(c,'Excluded purchase',-20000,ignored='everything',posted=day)
        self.client.put(f'/api/transactions/{tx}/splits',json={
            'expected_amount':-16000,'parts':[
                {'amount':-6000,'category':'Groceries'},
                {'amount':-5000,'category':'Shopping'},
                {'amount':-5000,'category':'Shopping','ignored':'everything'}
            ]}).raise_for_status()
        report=self.client.get('/api/insights?day=2026-12-30').json()
        self.assertEqual([(r['id'],r['amount']) for r in report['top']],[(tx,-11000),(second,-9000)])
        self.assertEqual(report['current']['expense'],20000)
        self.assertEqual({r['name']:r['amount'] for r in report['changes']},{'Groceries':6000,'Shopping':14000})

    def test_insight_trackers(self):
        url='/api/insights/tracker'
        v=dict(kind='Debt',name='Car',target=20000,balance=12000,apr=0,monthly=1000,extra=1000)
        self.client.post(url,json=v).raise_for_status()
        def read():
            return self.client.get('/api/insights?day=2026-12-30').json()['trackers']
        t=read()[0]
        self.assertEqual((t['base']['months'],t['plan']['months']),(12,6))
        v.update(kind='Savings',target=20500)
        self.client.post(url+'?item='+str(t['id']),json=v).raise_for_status()
        self.assertEqual(read()[0]['months'],9)
        self.client.delete(url+'/'+str(t['id']),headers={'Content-Type':'application/json'}).raise_for_status()
        self.assertFalse(read())
        import insights
        self.assertIsNone(insights.payoff(100000,1200,1000))
        self.assertEqual(insights.payoff(100000,1200,101000)['interest'],1000)

    def test_alerts(self):
        def inbox():
            return self.client.get('/api/alerts',params={'as_of':self.today.isoformat()}).json()['items']
        self.assertEqual(inbox(),[])
        self.post('recurring',dict(name='Video',amount=-1000,account_id=1,cadence='monthly',kind='subscription',next_due=self.today.isoformat())).raise_for_status()
        with m.db() as c:
            c.execute("INSERT INTO plaid_items(item_id,institution,token) VALUES('abc','Bank',?)",(b'test',))
            c.execute("INSERT INTO plaid_sync_status VALUES('abc',CURRENT_TIMESTAMP,'ITEM_LOGIN_REQUIRED')")
            c.execute('INSERT INTO cash_minimum VALUES(1,120000)')
            self.tx(c,'Town Payroll',20000,'Income')
            for _ in range(2):
                self.tx(c,'Shop',-4100,'Shopping')
            c.execute("INSERT INTO fm_budgets VALUES('Shopping',10000)")
            c.execute("INSERT INTO bills(name,due,amount,cadence) VALUES('Water',?,2500,'monthly')",((self.today+timedelta(days=1)).isoformat(),))
            self.tx(c,'Video',-1000,posted=self.today-timedelta(days=30))
            self.tx(c,'Video',-1200)
        self.assertEqual({a['kind'] for a in inbox()},set('bill paycheck duplicate price budget connection balance'.split()))
        key=inbox()[0]['key']
        for action,status in [('read','read'),('dismiss','dismiss'),('read','dismiss'),('restore','new')]:
            self.client.post('/api/alerts/state',json=dict(action=action,keys=[key])).raise_for_status()
            self.assertEqual(inbox()[0]['status'],status)
        self.client.put('/api/alerts/settings',json={'threshold':90,'muted':['connection']}).raise_for_status()
        self.assertFalse({'budget','connection'} & {a['kind'] for a in inbox()})
        self.assertEqual(self.client.put('/api/alerts/settings',json={'lead':-1}).status_code,422)


    def test_recurring_suggestion_lifecycle(self):
        with m.db() as c:
            for n in (0,7,14):
                self.tx(c,'News',-500,posted=self.today-timedelta(days=n))
        d=self.get()
        item=d['suggestions'][0]
        self.assertEqual((item['annual'],d['tracking']['annual'],d['forecast']['expense']),(26000,0,0))
        for hidden in (True,False):
            self.post('recurring-visibility',dict(token=item['token'],hidden=hidden)).raise_for_status()
            self.assertEqual(len(self.get()['suggestions']),int(not hidden))
        data=dict(name='Weekly paper',merchant='News',kind='subscription',amount=-500,
                  account_id=1,next_due=item['next_due'],cadence='weekly')
        self.post('recurring',data).raise_for_status()
        self.assertEqual(self.post('recurring',data).status_code,409)
        d=self.get()
        self.assertEqual((d['suggestions'],d['tracking']['annual'],d['forecast']['expense']),([],26000,0))

    def test_subscription_history(self):
        with m.db() as c:
            for n,amount in ((31,-950),(1,-1150)):
                self.tx(c,'Video',amount,posted=self.today-timedelta(days=n))
            self.tx(c,'Gym',-5000,posted=self.today-timedelta(days=65))
        for name,cost in [('Video',950),('Gym',5000)]:
            self.post('recurring',dict(name=name,amount=-cost,kind='subscription',
                cadence='monthly',account_id=1,next_due=self.today.isoformat())).raise_for_status()
        video,gym=self.get()['recurring']
        self.assertEqual(video['increase'],200)
        self.assertTrue(gym['inactive'])
        self.assertFalse(video['inactive'])
        self.assertEqual(self.get()['tracking']['annual'],71400)

    def test_recurring_bills_and_card_guard(self):
        with m.db() as c:
            c.execute("INSERT INTO bills(name,due,amount,cadence) VALUES('Music',?,900,'monthly')",(self.today.isoformat(),))
        v=dict(name='Music',kind='subscription',cadence='monthly',amount=-900,next_due=self.today.isoformat())
        self.assertEqual(self.post('recurring',dict(v,forecast=True)).status_code,409)
        self.assertEqual(self.post('recurring',dict(v,name='Cinema',account_id=2,forecast=True)).status_code,422)
        self.post('recurring',dict(v,account_id=2)).raise_for_status()
        d=self.get()
        self.assertEqual(d['tracking']['annual'],10800)
        self.assertTrue(d['recurring'][0]['in_bills'])
        self.assertEqual(len([e for e in d['events'] if e['date']==v['next_due']]),1)

    def test_recurring_all_intervals(self):
        for cadence in f.CADENCES:
            dates=[f.occurrence(self.today,cadence,0)]
            for n in (1,2):
                dates.append(self.today-timedelta(days=n*{'weekly':7,'biweekly':14,'monthly':30,'quarterly':91,'annual':365}[cadence]))
            rows=[dict(account_id=1,merchant='Store',amount=-600,posted=d.isoformat()) for d in dates]
            self.assertEqual(f.recurring_candidates(rows,self.today)[0]['cadence'],cadence)

    def test_description_rule_range_account_and_alias(self):
        rule=dict(match_on='description',merchant='Market #',minimum=500,maximum=800,
                  account_id=1,direction='expense',category='Food',alias='Market')
        self.post('rule',rule).raise_for_status()
        with m.db() as c:
            for amount in (-499,-500,-800,-801,500,-600):
                i=self.tx(c,'POS',amount)
                c.execute("INSERT INTO tx_identity(tx_id,description) VALUES(?,'MARKET #12')",(i,))
                if amount==-600:
                    c.execute('UPDATE transactions SET account_id=2 WHERE id=?',(i,))
                self.assertEqual(f.apply_new_rule(c,i),amount in (-500,-800))
        self.assertEqual(self.client.get('/api/transactions/page?q=Market').json()['total'],2)
        self.assertEqual(self.post('rule',dict(rule,minimum=900)).status_code,422)
        self.assertEqual(self.post('rule',dict(rule,amount=600)).status_code,422)

    def test_alias_history_undo_preserves_bank_name(self):
        with m.db() as c:
            i=self.tx(c,'POS Market',-750)
        rule=dict(merchant='market',match_on='contains',alias='Market',apply_historical=True)
        preview=self.post('rule/preview',rule).json()
        self.assertEqual(preview['examples'][0]['merchant'],'POS Market')
        self.post('rule',dict(rule,preview_digest=preview['digest'])).raise_for_status()
        with m.db() as c:
            audit=c.execute('SELECT id FROM audit WHERE tx_id=?',(i,)).fetchone()[0]
        self.client.post(f'/api/audit/{audit}/undo',json={}).raise_for_status()
        t=self.client.get(f'/api/review/{i}').json()
        self.assertEqual((t['merchant'],t['display_name']),('POS Market',''))

    def test_merchant_overview(self):
        with m.db() as c:
            i=self.tx(c,'Market',-1234,'Groceries')
            self.tx(c,'MARKET',-234,'Internal Transfers')
            self.tx(c,'Market',-900,ignored='everything')
            self.tx(c,'Market Street',-777)
        self.post('rule',dict(merchant='Market',category='Food')).raise_for_status()
        d=self.client.get(f'/api/merchant/{i}').json()
        self.assertEqual((d['months'][self.month],d['year'],d['average'],len(d['history']),d['default']),
                         (1234,1234,1234,3,'Food'))

    def test_review_modes_and_flags(self):
        with m.db() as c:
            for days in (60,30):
                self.tx(c,'Music',-900,'Music',posted=self.today-timedelta(days=days))
            rise=self.tx(c,'Music',-1200,'Music')
            normal=self.tx(c,'Cafe',-700,'Food')
            duplicate=self.tx(c,'Cafe',-700,'Food')
            missing=self.tx(c,'Other',-200)
            for days in (10,20,30):
                self.tx(c,'Fuel',-2000,'Gas',posted=self.today-timedelta(days=days))
            high=self.tx(c,'Fuel',-8100,'Gas')
        def queue(mode):
            return {r['id']:r['kind'] for r in self.client.get(f'/api/review?start={self.today}&end={self.today}&mode={mode}').json()}
        self.assertEqual(queue('attention'),{rise:'increase',duplicate:'duplicate',missing:'',high:'high'})
        self.assertIn(normal,queue('unreviewed'))
        url=f'/api/review/{duplicate}'
        self.client.post(url,json={'version':self.client.get(url).json()['version']}).raise_for_status()
        self.assertNotIn(duplicate,queue('attention'))
        self.assertNotIn(duplicate,queue('unreviewed'))
        self.assertIn(duplicate,queue('all'))
        self.assertTrue(self.client.get(url+'?include_reviewed=true').json()['reviewed'])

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
