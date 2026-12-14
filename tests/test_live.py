import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as m
import plaid_sync as p
from test_plaid import ACCOUNT, TX, page

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        for name in ('DB','SANDBOX','LIVE','DEMO'): self.addCleanup(setattr,m,name,getattr(m,name))
        self.addCleanup(setattr,p,'PRODUCTION',p.PRODUCTION)
        m.DB=Path(self.temp.name)/'plaid-live.sqlite3'; m.SANDBOX=False; m.LIVE=True; m.DEMO=False; p.PRODUCTION=True
        env=patch.dict(os.environ,{'PLAID_CLIENT_ID':'fake','PLAID_PRODUCTION_SECRET':'fake-live','FOLIO_LOCAL_PASSWORD':'a-long-test-password','FOLIO_CONFIRM_FREE_TRIAL':'YES'});env.start();self.addCleanup(env.stop)
        m.init();self.c=TestClient(m.app,headers={'Authorization':'Basic '+__import__('base64').b64encode(b'folio:a-long-test-password').decode()})
    def post(self,path,data=None): return self.c.post('/api/plaid/'+path,json=data or {})
    def test_auth(self):
        self.assertEqual(TestClient(m.app).get('/api/state').status_code,401)
        self.assertEqual(self.c.get('/api/state').status_code,200)
        self.assertEqual(self.c.get('/api/state').json()['live'],True)
    def test_trial_gate(self):
        with patch.dict(os.environ,{'FOLIO_CONFIRM_FREE_TRIAL':'NO'}),patch.object(p,'call') as call:
            self.assertEqual(self.post('link').status_code,403);call.assert_not_called()
    def test_live_secrets_separate(self):
        with patch.dict(os.environ,{'PLAID_PRODUCTION_SECRET':'','PLAID_SECRET':'sandbox-secret'}),patch.object(p,'call') as call:
            self.assertEqual(self.post('link').status_code,409);call.assert_not_called()
    def test_csv_blocked(self):
        self.assertEqual(self.c.post('/api/import/rocketmoney',json={'text':'x'}).status_code,409)
    def test_exchange_and_sync(self):
        self.assertEqual(self.post('exchange',{'public_token':'public-sandbox-fake'}).status_code,422)
        with patch.object(p,'call',return_value={'item_id':'live1','access_token':'access-production-fake'}):
            self.assertEqual(self.post('exchange',{'public_token':'public-production-fake','institution':'Test Bank'}).status_code,200)
        with patch.object(p,'call',side_effect=[{'accounts':[ACCOUNT]},page([TX])]):
            self.assertEqual(self.post('sync/live1').json()['added'],1)
        self.assertTrue((m.DB.parent/'plaid-production.key').exists()); self.assertFalse((m.DB.parent/'plaid-sandbox.key').exists())
        self.assertNotIn('access-production-fake',self.c.get('/api/plaid/status').text)
        with patch.object(p,'call') as call:
            self.assertEqual(self.post('exchange',{'public_token':'public-production-another','institution':'Test Bank'}).status_code,409);call.assert_not_called()
    def test_local_limit(self):
        with m.db() as c:
            c.executemany('INSERT INTO plaid_items(item_id,institution,token) VALUES(?,?,?)',[(str(i),str(i),b'fake') for i in range(10)])
        with patch.object(p,'call') as call:
            self.assertEqual(self.post('link').status_code,409);call.assert_not_called()
    def test_live_request_target(self):
        import json, io
        class Response(io.BytesIO): pass
        with patch.object(p,'urlopen',return_value=Response(b'{"ok":true}')) as url:
            self.assertEqual(p.call('/accounts/get',access_token='fake'),{'ok':True})
            req=url.call_args.args[0]
            self.assertEqual(req.full_url,'https://production.plaid.com/accounts/get')
            self.assertEqual(json.loads(req.data)['secret'],'fake-live')
        with self.assertRaises(RuntimeError):p.call('/transfer/create')
