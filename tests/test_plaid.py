import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as m
import plaid_sync as p

ACCOUNT={'account_id':'a1','name':'Test checking','mask':'0001','type':'depository','balances':{'current':1234.56,'iso_currency_code':'USD'}}
TX={'transaction_id':'t1','account_id':'a1','date':'2026-12-10','amount':12.34,'name':'Test shop','pending':False,'iso_currency_code':'USD'}
def page(added=(),modified=(),removed=(),cursor='c1',more=False):
    return {'added':list(added),'modified':list(modified),'removed':list(removed),'next_cursor':cursor,'has_more':more}

class PlaidTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr,m,'DB',m.DB);self.addCleanup(setattr,m,'SANDBOX',m.SANDBOX);self.addCleanup(setattr,m,'DEMO',m.DEMO)
        m.DB=Path(self.temp.name)/'test.sqlite3';m.SANDBOX=True;m.DEMO=False;m.init()
        env=patch.dict(os.environ,{'PLAID_CLIENT_ID':'fake','PLAID_SECRET':'fake'});env.start();self.addCleanup(env.stop)
        self.c=TestClient(m.app)
        with m.db() as c: c.execute('INSERT INTO plaid_items(item_id,institution,token) VALUES(?,?,?)',('i1','Test Bank',p.cipher(m.DB).encrypt(b'access-sandbox-fake')))
    def post(self,path,data=None):return self.c.post('/api/plaid/'+path,json=data or {})
    def sync(self,*pages):
        with patch.object(p,'call',side_effect=[{'accounts':[ACCOUNT]},*pages]) as call:
            r=self.post('sync/i1'); return r,call
    def txs(self): return self.c.get('/api/state').json()['transactions']
    def test_dashboard_subtypes(self):
        accounts=[dict(ACCOUNT,subtype='checking'),dict(ACCOUNT,account_id='a2',name='Reserve',subtype='savings')]
        with patch.object(p,'call',side_effect=[{'accounts':accounts},page()]):
            self.post('sync/i1').raise_for_status()
        rows=self.c.get('/api/workspace').json()['accounts']
        self.assertEqual([(a['kind'],a['deposit_type']) for a in rows],[('cash','checking'),('cash','savings')])

    def test_sandbox_only(self):
        m.SANDBOX=False
        self.assertEqual(self.post('link').status_code,403)
        self.assertEqual(self.post('sync/i1').status_code,403)
        self.assertEqual(self.c.get('/api/plaid/status').json()['items'],[])
    def test_no_real_csv(self):
        self.assertEqual(self.c.post('/api/import/rocketmoney',json={'text':'x'}).status_code,409)
    def test_link(self):
        with patch.object(p,'call',return_value={'link_token':'link-sandbox-fake'}) as call:
            self.assertEqual(self.post('link').json()['link_token'],'link-sandbox-fake')
            self.assertEqual(call.call_args.kwargs['products'],['transactions'])
    def test_liabilities_consent_updates_existing_item_only(self):
        with m.db() as c: before=tuple(c.execute('SELECT * FROM plaid_items').fetchone())
        with patch.object(p,'call',return_value={'link_token':'link-sandbox-update'}) as call:
            r=self.post('liabilities-consent/i1');self.assertEqual(r.status_code,200)
            self.assertEqual(r.json(),{'link_token':'link-sandbox-update'})
            self.assertEqual(call.call_count,1)
            self.assertEqual(call.call_args.args,('/link/token/create',))
            self.assertEqual(call.call_args.kwargs['access_token'],'access-sandbox-fake')
            self.assertEqual(call.call_args.kwargs['additional_consented_products'],['liabilities'])
            self.assertNotIn('products',call.call_args.kwargs)
            self.assertNotIn('transactions',call.call_args.kwargs)
        with m.db() as c:
            self.assertEqual(tuple(c.execute('SELECT * FROM plaid_items').fetchone()),before)
            self.assertEqual(c.execute('SELECT count(*) FROM plaid_items').fetchone()[0],1)
    def test_liabilities_consent_missing_item_and_workspace(self):
        with patch.object(p,'call') as call:
            self.assertEqual(self.post('liabilities-consent/missing').status_code,404)
            m.SANDBOX=False
            self.assertEqual(self.post('liabilities-consent/i1').status_code,403)
            call.assert_not_called()
    def test_liabilities_consent_api_error(self):
        with patch.object(p,'call',side_effect=p.PlaidError('PRODUCTS_NOT_SUPPORTED')):
            r=self.post('liabilities-consent/i1');self.assertEqual(r.status_code,502)
            self.assertEqual(r.json()['detail'],'Plaid: PRODUCTS_NOT_SUPPORTED')
    def test_exchange_encrypts_and_hides(self):
        self.assertEqual(self.post('exchange',{'public_token':'public-production-fake'}).status_code,422)
        with patch.object(p,'call',return_value={'item_id':'i2','access_token':'access-sandbox-secret'}):
            self.assertEqual(self.post('exchange',{'public_token':'public-sandbox-fake'}).status_code,200)
        with m.db() as c: raw=c.execute("SELECT token FROM plaid_items WHERE item_id='i2'").fetchone()[0]
        self.assertNotIn(b'access-sandbox-secret',raw)
        self.assertEqual(p.cipher(m.DB).decrypt(raw),b'access-sandbox-secret')
        self.assertNotIn('access-sandbox-secret',self.c.get('/api/plaid/status').text)
        self.assertEqual((m.DB.parent/'plaid-sandbox.key').stat().st_mode & 0o777,0o600)
    def test_sync_idempotent_and_signed(self):
        r,call=self.sync(page([TX]));self.assertEqual(r.json()['added'],1)
        self.assertNotIn('cursor',call.call_args_list[1].kwargs)
        r,call=self.sync(page([TX],cursor='c2'));self.assertEqual(r.json()['added'],0)
        self.assertEqual(call.call_args_list[1].kwargs['cursor'],'c1')
        self.assertEqual(len(self.txs()),1);self.assertEqual(self.txs()[0]['amount'],-1234)
        self.assertEqual(self.c.get('/api/state').json()['accounts'][0]['balance'],123456)
    def test_card_suffix_extraction_is_conservative(self):
        for data,expected in [({'account_owner':'Jane Doe ****0421'},'0421'),({'account_owner':'Jane Doe 0421'},'0421'),({'account_owner':'9876'},'9876'),({'original_description':'Store CARD ENDING 0421'},'0421'),({'original_description':'Store 0421'},None),({'account_owner':'Jane Doe'},None),({'account_owner':'Jane ****0421','original_description':'CARD 9876'},None),({'account_owner':'1234567812340421'},None)]:
            self.assertEqual(p.card_suffix(data),expected,data)
    def test_card_suffix_sync_and_history_without_mutating_records(self):
        credit=dict(ACCOUNT,type='credit',name='Test card')
        with patch.object(p,'call',side_effect=[{'accounts':[credit]},page([dict(TX,account_owner='Example Person ****0421')])]) as call:
            self.assertEqual(self.post('sync/i1').status_code,200)
            self.assertTrue(call.call_args_list[1].kwargs['options']['include_original_description'])
        self.assertEqual(self.c.get('/api/transactions/page').json()['transactions'][0]['card_suffix'],'0421')
        with m.db() as c:
            before=tuple(c.execute('SELECT * FROM transactions').fetchone());item=tuple(c.execute('SELECT * FROM plaid_items').fetchone())
        with patch.object(p,'call',return_value={'transactions':[dict(TX,account_owner='9876'),dict(TX,transaction_id='unmatched',account_owner='9999')],'total_transactions':2}) as call:
            result=self.post('card-suffixes/i1').json();self.assertEqual(result,{'scanned':2,'matched':1,'identified':1})
            self.assertEqual(call.call_args.args,('/transactions/get',));self.assertEqual(call.call_args.kwargs['options']['account_ids'],['a1'])
        self.assertEqual(self.c.get('/api/transactions/page').json()['transactions'][0]['card_suffix'],'9876')
        with m.db() as c:
            self.assertEqual(tuple(c.execute('SELECT * FROM transactions').fetchone()),before);self.assertEqual(tuple(c.execute('SELECT * FROM plaid_items').fetchone()),item)
            self.assertEqual(c.execute('SELECT count(*) FROM plaid_card_suffix').fetchone()[0],1)
        self.assertNotIn('Example Person',self.c.get('/api/transactions/page').text)
        with patch.object(p,'call',side_effect=[{'accounts':[credit]},page(modified=[TX],cursor='c2')]):self.assertEqual(self.post('sync/i1').status_code,200)
        self.assertIsNone(self.c.get('/api/transactions/page').json()['transactions'][0]['card_suffix'])
    def test_card_suffix_history_no_credit_accounts(self):
        self.sync(page([TX]))
        with patch.object(p,'call') as call:
            self.assertEqual(self.post('card-suffixes/i1').json(),{'scanned':0,'matched':0,'identified':0});call.assert_not_called()
    def test_finance_rule_and_snapshot_on_sync(self):
        r=self.c.post('/api/finance/rule',json={'merchant':'Test shop','direction':'expense','category':'Shopping','tags':'auto'})
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.sync(page([TX]))[0].status_code,200)
        t=self.txs()[0];self.assertEqual((t['category'],t['tags']),('Shopping','auto'))
        self.assertEqual(self.c.get('/api/finance').json()['snapshots'][-1]['total'],123456)
        self.c.patch('/api/transactions/'+str(t['id']),json={'category':'Groceries','note':'Keep','ignored':'','tags':'manual'})
        self.assertEqual(self.sync(page(modified=[dict(TX,amount=13.50)]))[0].status_code,200)
        t=self.txs()[0];self.assertEqual((t['category'],t['note'],t['tags']),('Groceries','Keep','manual'))
    def test_edits_survive_modification(self):
        self.sync(page([TX])); t=self.txs()[0]
        self.c.patch('/api/transactions/'+str(t['id']),json={'category':'Groceries','note':'Keep','ignored':'budget','tags':'home'})
        self.sync(page(modified=[dict(TX,amount=13.50)]))
        t=self.txs()[0];self.assertEqual((t['amount'],t['category'],t['note'],t['ignored'],t['tags']),(-1350,'Groceries','Keep','budget','home'))
    def test_removed_and_pending(self):
        self.sync(page([TX,dict(TX,transaction_id='pending',pending=True)]))
        self.assertEqual(len(self.txs()),1)
        self.sync(page(removed=[{'transaction_id':'t1'}]))
        self.assertEqual(self.txs(),[])
        self.assertNotIn('Test shop',self.c.get('/api/export').text)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],1)
    def test_pagination_restart(self):
        r,call=self.sync(page([TX],cursor='intermediate',more=True),p.PlaidError('TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION'),page([TX],cursor='complete'))
        self.assertEqual(r.status_code,200);self.assertEqual(len(self.txs()),1)
        self.assertNotIn('cursor',call.call_args_list[3].kwargs)
    def test_failed_page_leaves_cursor_and_data(self):
        self.sync(page([TX],cursor='original'))
        r,_=self.sync(page([dict(TX,transaction_id='t2')],cursor='intermediate',more=True),p.PlaidError('NETWORK_OR_RESPONSE_ERROR'))
        self.assertEqual(r.status_code,502);self.assertEqual(len(self.txs()),1)
        with m.db() as c:self.assertEqual(c.execute("SELECT cursor FROM plaid_items WHERE item_id='i1'").fetchone()[0],'original')
    def test_balance_types(self):
        self.assertEqual(p.account_data(dict(ACCOUNT,type='credit')),('credit',-123456))
        self.assertEqual(p.account_data(dict(ACCOUNT,type='loan')),('liability',-123456))
        self.assertIsNone(p.account_data(dict(ACCOUNT,balances={'current':10,'iso_currency_code':'EUR'})))

if __name__=='__main__': unittest.main()
