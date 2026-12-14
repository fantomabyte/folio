import tempfile, unittest
from pathlib import Path
from datetime import date
from fastapi.testclient import TestClient
import app as m

class WorkspaceTests(unittest.TestCase):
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
