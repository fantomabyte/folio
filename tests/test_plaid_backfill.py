"""Offline synchronization tests for historical import overlap holds."""
import unittest
from unittest.mock import patch
import app as m
import plaid_sync as p
from test_plaid import ACCOUNT, TX, page
import test_plaid as helpers


class BackfillTests(unittest.TestCase):
    def setUp(self):
        helpers.PlaidTests.setUp(self)
        blocker = patch.object(p, 'urlopen', side_effect=AssertionError('Unexpected network call'))
        blocker.start()
        self.addCleanup(blocker.stop)
        self.sync(page([TX], cursor='initial'))
        with m.db() as c:
            self.account = c.execute('SELECT id FROM accounts').fetchone()[0]
            c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,external_key) VALUES(?,?,?,?,?,?)',
                      (self.account, '2026-12-01', 'Old shop', -500, 'Groceries', 'rm:synthetic'))

    sync = helpers.PlaidTests.sync
    post = helpers.PlaidTests.post
    txs = helpers.PlaidTests.txs

    def incoming(self, **fields):
        return dict(TX, **({'transaction_id':'historical', 'date':'2026-12-01', 'amount':5, 'name':'Old shop'} | fields))

    def queued(self):
        with m.db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM plaid_backfill_review ORDER BY external_key')]

    def test_overlap_not_inserted_and_cursor_advances(self):
        r,_ = self.sync(page([self.incoming()], cursor='next'))
        self.assertEqual(r.status_code,200)
        self.assertEqual((r.json()['added'], r.json()['backfill_pending']), (0,1))
        self.assertEqual(len(self.txs()),2)
        self.assertEqual(self.queued()[0]['amount'],-500)
        self.assertEqual(self.queued()[0]['status'],'held')
        self.assertEqual(self.c.get('/api/plaid/status').json()['items'][0]['backfill_pending'],1)
        with m.db() as c:
            self.assertEqual(c.execute('SELECT cursor FROM plaid_items').fetchone()[0],'next')

    def test_different_amount_and_old_date_held(self):
        self.sync(page([self.incoming(date='2020-01-01', amount=77, name='Different')]))
        self.assertEqual(len(self.queued()),1)
        self.assertEqual(len(self.txs()),2)

    def test_cutoff_and_new_transactions(self):
        r,_ = self.sync(page([self.incoming(date='2026-12-04'), self.incoming(transaction_id='new',date='2026-12-05')]))
        self.assertEqual((r.json()['added'], r.json()['backfill_pending']),(1,1))
        self.assertEqual(len(self.txs()),3)

    def test_existing_plaid_id_updated_with_metadata(self):
        tx = next(t for t in self.txs() if t['external_key'].startswith('plaid:'))
        self.c.patch('/api/transactions/'+str(tx['id']),json={'category':'Groceries','note':'Keep','ignored':'budget','tags':'home'})
        self.sync(page(modified=[dict(TX,date='2026-12-01',amount=6)]))
        updated = next(t for t in self.txs() if t['id']==tx['id'])
        self.assertEqual((updated['amount'],updated['note']),(-600,'Keep'))
        self.assertEqual(self.queued(),[])

    def test_hold_is_idempotent_and_modification_stays_held(self):
        self.sync(page([self.incoming()]))
        self.sync(page([self.incoming()]))
        self.sync(page(modified=[self.incoming(date='2026-12-12',amount=8)]))
        self.assertEqual(len(self.queued()),1)
        self.assertEqual((self.queued()[0]['posted'],self.queued()[0]['amount']),('2026-12-12',-800))
        self.assertEqual(len(self.txs()),2)

    def test_removed_unavailable_and_readded(self):
        self.sync(page([self.incoming()]))
        r,_=self.sync(page(removed=[{'transaction_id':'historical'}]))
        self.assertEqual((self.queued()[0]['status'],r.json()['backfill_pending']),('removed',0))
        self.sync(page([self.incoming()]))
        self.sync(page(modified=[self.incoming(pending=True)]))
        self.assertEqual(self.queued()[0]['status'],'unavailable')
        self.sync(page([self.incoming()]))
        self.assertEqual(self.queued()[0]['status'],'held')
        self.assertEqual(len(self.txs()),2)

    def test_page_failure_rolls_back_queue_and_cursor(self):
        r,_=self.sync(page([self.incoming()],cursor='intermediate',more=True),page([self.incoming(transaction_id='bad',date='invalid')],cursor='final'))
        self.assertEqual(r.status_code,502)
        self.assertEqual(self.queued(),[])
        with m.db() as c:
            self.assertEqual(c.execute('SELECT cursor FROM plaid_items').fetchone()[0],'initial')

    def test_deferred_source_extends_cutoff(self):
        import json
        with m.db() as c:
            c.execute('CREATE TABLE rm_batch(id TEXT PRIMARY KEY,status TEXT)')
            c.execute('CREATE TABLE rm_sources(batch_id TEXT,source_json TEXT)')
            c.execute("INSERT INTO rm_batch VALUES('test','applied')")
            c.execute('INSERT INTO rm_sources VALUES(?,?)', ('test', json.dumps({'target_id':self.account,'posted':'2026-12-11','original_date':'2026-12-12'})))
        r,_ = self.sync(page([self.incoming(date='2026-12-15'), self.incoming(transaction_id='new',date='2026-12-16')]))
        self.assertEqual((r.json()['added'],r.json()['backfill_pending']),(1,1))

    def test_other_accounts_not_held(self):
        account2 = dict(ACCOUNT,account_id='a2',mask='0002')
        with patch.object(p,'call',side_effect=[{'accounts':[ACCOUNT,account2]},page([self.incoming(account_id='a2')])]):
            r=self.post('sync/i1')
        self.assertEqual(r.json()['added'],1)
        self.assertEqual(self.queued(),[])


if __name__=='__main__': unittest.main()
