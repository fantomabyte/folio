import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
import app as m

class QuickDrillTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        for k in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,k,getattr(m,k))
        m.DB=Path(temp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False
        m.init();self.client=TestClient(m.app)
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Checking','cash',0)")
            c.executemany('INSERT INTO transactions(id,account_id,posted,merchant,amount,category,ignored,note,tags) VALUES(?,1,?,?,?,?,?,?,?)',[
                (1,'2026-02-01','A',-10000,'Uncategorized','','keep note','Existing'),
                (2,'2026-02-28','B',-5000,'Groceries','','',''),
                (3,'2026-03-01','C',-2000,'Groceries','','',''),
                (4,'2026-02-01','D',-1000,'Groceries','budget','',''),
                (5,'2026-02-03','E',1000,'Groceries','','',''),
                (6,'2026-02-04','F',-1000,'Shopping','','','New')])
    def quick(self,id,field,expected,value):return self.client.patch(f'/api/transactions/{id}/quick-label',json={'field':field,'expected':expected,'value':value})
    def test_quick_changes_one_field_and_audits(self):
        self.assertEqual(self.quick(1,'category','Uncategorized','Groceries').status_code,200)
        self.assertEqual(self.quick(1,'tags','Existing','Existing, New').status_code,200)
        self.assertEqual(self.quick(1,'category','Uncategorized','Shopping').status_code,409)
        self.assertEqual(self.quick(1,'category','Groceries','Nonexistent').status_code,422)
        with m.db() as c:
            t=c.execute('SELECT * FROM transactions WHERE id=1').fetchone();self.assertEqual((t['category'],t['tags'],t['note'],t['ignored'],t['amount']),('Groceries','Existing, New','keep note','',-10000))
            audits=c.execute('SELECT id FROM audit ORDER BY id').fetchall();self.assertEqual(len(audits),2)
        self.assertEqual(self.client.post(f'/api/audit/{audits[-1][0]}/undo',json={}).status_code,200)
        with m.db() as c:self.assertEqual(c.execute('SELECT tags FROM transactions WHERE id=1').fetchone()[0],'Existing')
    def test_drill_dates_and_same_split_predicate(self):
        self.assertEqual(self.client.put('/api/transactions/1/splits',json={'expected_amount':-10000,'parts':[{'amount':-5000,'category':'Groceries','ignored':'budget'},{'amount':-5000,'category':'Shopping'}]}).status_code,200)
        self.assertEqual(self.quick(1,'category','Uncategorized','Groceries').status_code,409)
        p={'category':'Groceries','start':'2026-02-01','end':'2026-02-28','spending':True,'excluded':''}
        r=self.client.get('/api/transactions/page',params=p).json();self.assertEqual([t['id'] for t in r['transactions']],[2])
        p['category']='Shopping';r=self.client.get('/api/transactions/page',params=p).json();self.assertEqual({t['id'] for t in r['transactions']},{1,6})
        self.assertEqual(self.client.get('/api/transactions/page?start=2026-03-01&end=2026-02-01').status_code,422)
        self.assertEqual(self.client.get('/api/transactions/page?start=bogus').status_code,422)
