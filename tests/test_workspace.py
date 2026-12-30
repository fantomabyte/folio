import tempfile, unittest
from pathlib import Path
from datetime import date
from fastapi.testclient import TestClient
import app as m

class WorkspaceTests(unittest.TestCase):
    def test_review_approve_skip_undo(self):
        day=date.today().isoformat()
        path='review?start='+day+'&end='+day
        with m.db() as c:
            c.execute("UPDATE transactions SET category='Uncategorized' WHERE id=3")
        ids=self.get(path)
        self.assertEqual(ids[0],3)
        self.assertNotIn(205,ids)
        before=self.get('workspace')['summary']
        card=self.get('review/3')
        response=self.c.post('/api/review/3',json={'version':card['version']})
        response.raise_for_status()
        self.assertEqual(self.get(path),ids[1:])
        self.assertEqual(self.get('workspace')['summary'],dict(before,pending=len(ids)-1))
        self.assertEqual(self.c.post('/api/review/3',json={'version':'wrong','undo':True}).status_code,409)
        self.c.post('/api/review/3',json={'version':response.json()['receipt'],'undo':True}).raise_for_status()
        self.assertEqual(self.get(path),ids)

    def test_review_stale_and_changed(self):
        version=self.get('review/2')['version']
        with m.db() as c:
            c.execute('UPDATE transactions SET amount=-400 WHERE id=2')
        self.assertEqual(self.c.post('/api/review/2',json={'version':version}).status_code,409)
        self.c.post('/api/review/2',json={'version':self.get('review/2')['version']}).raise_for_status()
        with m.db() as c:
            c.execute('UPDATE transactions SET amount=-500 WHERE id=2')
        self.assertEqual(self.get('review/2')['amount'],-500)

    def test_watch_totals_and_exact_merchant(self):
        day=date.today().isoformat()
        with m.db() as c:
            c.execute("""INSERT INTO tx_splits VALUES(2,-100,'[{"amount":-70,"category":"Food","ignored":""},{"amount":-30,"category":"Other","ignored":"budget"}]')""")
        pins=self.get('workspace/watch?as_of='+day)
        for kind in ('merchant','category'):
            self.assertEqual(sum(p['total'] for p in pins if p['kind']==kind),20270)
        data=self.get(f'workspace/breakdown?metric=expense&start={day}&end={day}&merchant=Amazon%202')
        self.assertEqual([x['amount'] for x in data['entries']],[-70])
        self.assertNotIn('Amazon 205',self.get('workspace/merchants?q=205'))

    def test_watch_elapsed_days(self):
        with m.db() as c:
            c.executemany("INSERT INTO transactions(account_id,posted,merchant,amount,category) VALUES(1,?,'Market',?,'Food')",[('2024-02-29',-55),('2024-03-01',-100),('2024-03-02',-50)])
        def values(day):
            r=next(x for x in self.get('workspace/watch?as_of=2024-03-'+day) if x['name']=='Market')
            return r['total'],r['prior']
        self.assertEqual(values('01'),(100,0))
        self.assertEqual(values('31'),(150,55))

    def test_upcoming_unique_payment_match(self):
        day=date.today().isoformat()
        with m.db() as c:
            c.execute("INSERT INTO bills(name,amount,due) VALUES('Market',500,?)",(day,))
            c.execute("INSERT INTO transactions(account_id,posted,merchant,amount) VALUES(1,?,'Market',-500)",(day,))
        def matched():
            return self.get('cash-flow?as_of='+day)['upcoming'][0].get('possible')
        self.assertTrue(matched())
        with m.db() as c:
            self.assertFalse(c.execute("SELECT paid FROM bills WHERE name='Market'").fetchone()[0])
            c.execute("INSERT INTO transactions(account_id,posted,merchant,amount) VALUES(1,?,'Market',-500)",(day,))
        self.assertFalse(matched())

    def test_breakdown_matches_summary(self):
        with m.db() as c:
            c.executemany("INSERT INTO transactions(account_id,posted,merchant,amount,category) VALUES(1,?,'Test',?,?)",[(date.today().isoformat(),n,k) for n,k in [(400,'Income'),(500,'Internal Transfer'),(-50,'Savings Transfer')]])
            c.execute("""INSERT INTO tx_splits VALUES(2,-100,'[{"amount":-70,"category":"Food","ignored":""},{"amount":-30,"category":"Other","ignored":"budget"}]')""")
        summary=self.get('workspace')['summary']
        for metric in ('income','expense'):
            offset=total=0
            while True:
                data=self.get(f"workspace/breakdown?metric={metric}&start={summary['start']}&end={summary['end']}&offset={offset}")
                total+=sum(abs(r['amount']) for r in data['entries'])
                if not data['more']:break
                offset+=25
            self.assertEqual(total,summary[metric])
        self.assertEqual(summary['income'],400)
        self.assertEqual(summary['expense'],20270)
        self.assertEqual(summary["daily"],[[date.today().isoformat(),20270]])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        for name in ('DB','DEMO','LIVE','SANDBOX'):
            self.addCleanup(setattr,m,name,getattr(m,name))
        m.DB=Path(self.temp.name)/'workspace.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.c=TestClient(m.app)
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Checking','cash',100000),(2,'Mortgage','liability',-20000000),(3,'Existing home','asset',25000000)")
            c.executemany('INSERT INTO transactions(id,account_id,posted,merchant,amount,category,note,ignored,tags) VALUES(?,1,?,?,?,?,?,?,?)',[(i,date.today().isoformat(),'Amazon '+str(i),-100,'Shopping','note','budget' if i==1 else '', 'a, b' if i==2 else '') for i in range(1,206)])
            c.execute('INSERT INTO plaid_removed(tx_id) VALUES(205)')
    def get(self,path):return self.c.get('/api/'+path).json()
    def test_bounded_summary(self):
        w=self.get('workspace');self.assertEqual(len(w['transactions']),5);self.assertEqual(w['transactions'][0]['id'],204);self.assertEqual(w['summary']['expense'],20300);self.assertEqual(w['summary']['net_worth'],5100000)
    def test_pagination_stable_and_clamped(self):
        a=self.get('transactions/page');b=self.get('transactions/page?page=2');self.assertEqual((a['total'],a['size'],a['pages']), (204,25,9));self.assertEqual([x['id'] for x in a['transactions']],list(range(204,179,-1)));self.assertEqual(b['transactions'][0]['id'],179);self.assertEqual(self.get('transactions/page?page=100')['page'],9)
    def test_page_sizes_and_filters(self):
        for size in (10,25,50,100):self.assertEqual(len(self.get(f'transactions/page?size={size}')['transactions']),size)
        self.assertEqual(self.get('transactions/page?q=Amazon+1&excluded=budget')['total'],1);self.assertEqual(self.get('transactions/page?q=%25')['total'],0);self.assertEqual(self.get('transactions/page?category=Other')['total'],0);self.assertEqual(self.c.get('/api/transactions/page?size=500').status_code,422)
    def test_labels(self):
        self.assertEqual(self.get('workspace')['labels']['tags'],['a','b']);self.assertEqual(self.c.post('/api/labels',json={'kind':'tag','name':'New tag','color':'#abcd12'}).status_code,200);w=self.get('workspace')['labels'];self.assertIn('New tag',w['tags']);self.assertEqual(w['colors']['tag']['New tag'],'#abcd12');self.assertEqual(self.c.post('/api/labels',json={'kind':'tag','name':'bad','color':'red;'}).status_code,422)
    def test_account_transfer_and_combined_filters(self):
        with m.db() as c:
            c.executemany('INSERT INTO transactions(id,account_id,posted,merchant,amount,category) VALUES(?,2,?,?,?,?)',[(206+i,date.today().isoformat(),'Test '+str(i),-100-i,cat) for i,cat in enumerate(('Internal transfer',' INTERNAL TRANSFERS ','Internal Transfers','Credit Card Payment','Savings Transfer','Shopping','Internal transfer fee'))])
        def query(**params):
            r=self.c.get('/api/transactions/page',params=params);self.assertEqual(r.status_code,200);return r.json()
        self.assertEqual(query()['total'],207)
        self.assertEqual(query(account_id=2)['total'],3)
        self.assertEqual(query(account_id=2,transfers='true')['total'],7)
        self.assertEqual(query(account_id=2,category='Internal Transfers')['total'],0)
        self.assertEqual(query(account_id=2,category='Internal Transfers',transfers='true')['total'],1)
        self.assertEqual(query(account_id=1,excluded='budget',q='Amazon')['total'],1)
        self.assertEqual(query(account_id=999)['total'],0)
        self.assertEqual(self.c.get('/api/transactions/page?account_id=0').status_code,422)
    def test_sort_all_pages_and_validation(self):
        with m.db() as c:
            c.execute('UPDATE transactions SET amount=-9000 WHERE id=1')
            c.execute('UPDATE transactions SET amount=12000 WHERE id=2')
            c.execute("UPDATE transactions SET merchant='aaa' WHERE id=1")
        def query(**params):
            r=self.c.get('/api/transactions/page',params=params);self.assertEqual(r.status_code,200);return r.json()['transactions']
        self.assertEqual(query(sort='amount',direction='asc')[0]['id'],1)
        self.assertEqual(query(sort='amount',direction='desc')[0]['id'],2)
        self.assertEqual(query(sort='merchant',direction='asc')[0]['id'],1)
        a=query(sort='date',direction='asc',size=10);b=query(sort='date',direction='asc',size=10,page=2)
        self.assertEqual([t['id'] for t in a+b],list(range(1,21)))
        for sort in ('account','category','excluded','tags','notes','order'):
            for direction in ('asc','desc'):self.assertEqual(len(query(sort=sort,direction=direction)),25)
        for params in ({'sort':'amount; DROP TABLE transactions'},{'direction':'invalid'},{'transfers':'maybe'}):
            self.assertEqual(self.c.get('/api/transactions/page',params=params).status_code,422)
    def test_label_remove_and_restore_preserves_history_and_color(self):
        def save(kind,name,color='#123456'):
            return self.c.post('/api/labels',json=dict(kind=kind,name=name,color=color))
        def archive(kind,name):
            return self.c.post('/api/labels/archive',json=dict(kind=kind,name=name))
        self.assertEqual(save('category','Shopping').status_code,200)
        self.assertEqual(save('tag','New unused').status_code,200)
        self.assertEqual(self.c.post('/api/finance/budget',json={'category':'Shopping','amount':1000}).status_code,200)
        self.assertEqual(self.c.post('/api/finance/rule',json={'merchant':'Test','category':'Shopping','tags':'a','direction':'any'}).status_code,200)
        self.assertEqual(archive('category','Shopping').status_code,200)
        self.assertEqual(archive('tag','a').status_code,200)
        self.assertEqual(archive('tag','New unused').status_code,200)
        w=self.get('workspace')['labels'];self.assertNotIn('Shopping',w['categories']);self.assertNotIn('a',w['tags']);self.assertNotIn('New unused',w['tags'])
        self.assertEqual(w['archived'],{'category':['Shopping'],'tag':['a','New unused']});self.assertEqual(w['colors']['category']['Shopping'],'#123456')
        self.assertEqual(self.get('transactions/page?category=Shopping')['total'],204)
        with m.db() as c:
            self.assertEqual(tuple(c.execute('SELECT category,tags FROM transactions WHERE id=2').fetchone()),('Shopping','a, b'))
            self.assertEqual(c.execute('SELECT amount FROM fm_budgets WHERE category=?',('Shopping',)).fetchone()[0],1000)
            self.assertEqual(tuple(c.execute('SELECT category,tags FROM fm_rules WHERE merchant=?',('Test',)).fetchone()),('Shopping','a'))
        self.assertEqual(save('category','Shopping','#abcdef').status_code,200)
        self.assertEqual(save('tag','a').status_code,200)
        w=self.get('workspace')['labels'];self.assertIn('Shopping',w['categories']);self.assertIn('a',w['tags']);self.assertEqual(w['colors']['category']['Shopping'],'#abcdef')
        for name in ('Uncategorized','Internal Transfers','internal transfer','Credit Card Payment','Savings Transfer'):
            self.assertEqual(archive('category',name).status_code,422)
        self.assertEqual(archive('tag','Not present').status_code,404)
        self.assertEqual(archive('tag','a,b').status_code,422)
        m.LIVE=True
        self.assertEqual(archive('tag','a').status_code,401)
    def test_home_equity_replaces_existing_asset(self):
        prop={'address':'123 Example St','value':30000000,'as_of':date.today().isoformat(),'mortgage_id':2,'asset_id':3,'source':'Zillow (manually entered)'}
        self.assertEqual(self.c.post('/api/property',json=prop).status_code,200);w=self.get('workspace');self.assertEqual(w['property']['equity'],10000000);self.assertEqual(w['summary']['net_worth'],10100000);self.assertEqual(w['accounts'][1]['balance'],-20000000);self.assertEqual(w['accounts'][2]['balance'],25000000);self.assertEqual(self.c.request('DELETE','/api/property',json={}).status_code,200);self.assertEqual(self.get('workspace')['summary']['net_worth'],5100000)
    def test_property_validation(self):
        prop={'value':30000000,'as_of':date.today().isoformat(),'mortgage_id':1}
        self.assertEqual(self.c.post('/api/property',json=prop).status_code,422);self.assertIsNone(self.get('workspace')['property'])
    def test_routes(self):
        for p in ('Overview','Transactions','Accounts','Bills','Settings'):self.assertIn('Folio',self.c.get('/'+p+'/').text)
        self.assertEqual(self.c.get('/unknown/').status_code,404)
    def test_live_auth(self):
        m.LIVE=True
        self.assertEqual(self.c.get('/api/workspace').status_code,401);self.assertEqual(self.c.get('/api/transactions/page').status_code,401)
