import tempfile, unittest, os, sys
from pathlib import Path
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as m
CSV='Date,Original Date,Account Type,Account Name,Institution Name,Name,Amount,Category,Note,Ignored From,Transaction Tags\n2026-12-01,2026-12-01,Credit Card,Card,Bank,Shop,12.34,Shopping,Test,budget,personal\n'
class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); m.DB=Path(self.temp.name)/'test.sqlite3'; m.DEMO=False; m.init(); self.c=TestClient(m.app)
    def tearDown(self): self.temp.cleanup()
    def post(self,p,d): return self.c.post('/api/'+p,json=d)
    def test_empty(self): self.assertEqual(self.c.get('/api/state').json()['accounts'],[])
    def test_home(self): self.assertIn('Folio',self.c.get('/').text)
    def test_import(self):
        self.assertEqual(self.post('import/rocketmoney',{'text':CSV}).json()['new'],1)
        self.assertEqual(self.c.get('/api/state').json()['transactions'],[])
        self.assertEqual(self.post('import/rocketmoney',{'text':CSV,'confirm':True}).json()['imported'],1)
        t=self.c.get('/api/state').json()['transactions'][0];self.assertEqual((t['amount'],t['ignored'],t['tags'],t['note']),(-1234,'budget','personal','Test'))
        self.assertEqual(self.post('import/rocketmoney',{'text':CSV,'confirm':True}).json()['imported'],0)
    def test_bad_import(self): self.assertEqual(self.post('import/rocketmoney',{'text':CSV.replace('12.34','invalid'),'confirm':True}).status_code,422)
    def test_edit_undo(self):
        self.post('import/rocketmoney',{'text':CSV,'confirm':True});t=self.c.get('/api/state').json()['transactions'][0]
        self.assertEqual(self.c.patch('/api/transactions/'+str(t['id']),json={'category':'Gifts','ignored':''}).status_code,200)
        a=self.c.get('/api/state').json()['audit'][0];self.assertEqual(self.post('audit/'+str(a['id'])+'/undo',{}).status_code,200)
        self.assertEqual(self.c.get('/api/state').json()['transactions'][0]['category'],'Shopping')
    def test_accounts_bills(self):
        a=self.post('accounts',{'name':'Checking','balance':10000}).json()['id']
        self.assertEqual(self.post('transactions',{'account_id':a,'posted':'2026-12-01','merchant':'Store','amount':-500}).status_code,200)
        self.assertEqual(self.post('bills',{'name':'Electric','amount':2000,'due':'2026-12-20'}).status_code,200)
        self.assertEqual(len(self.c.get('/api/state').json()['bills']),1)
    def test_cross_origin(self): self.assertEqual(self.c.post('/api/accounts',json={'name':'Bad'},headers={'Origin':'https://example.com'}).status_code,403)
    def test_demo(self):
        m.DEMO=True;m.init();m.init();self.assertEqual(len(self.c.get('/api/state').json()['accounts']),6)
    def test_export(self):
        self.post('import/rocketmoney',{'text':CSV,'confirm':True});self.assertIn('-12.34',self.c.get('/api/export').text)
if __name__=='__main__': unittest.main()
