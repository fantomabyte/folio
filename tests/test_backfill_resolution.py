import unittest
from unittest.mock import patch
import app as m
import plaid_sync as p
from test_plaid import page
import test_plaid_backfill as helpers

class ResolutionTests(unittest.TestCase):
    setUp=helpers.BackfillTests.setUp
    sync=helpers.BackfillTests.sync
    post=helpers.BackfillTests.post
    incoming=helpers.BackfillTests.incoming
    queued=helpers.BackfillTests.queued
    txs=helpers.BackfillTests.txs

    def review(self):
        return self.c.get('/api/plaid/backfill/next').json()

    def decision(self, action='link'):
        r=self.review()
        d={'external_key':r['record']['external_key'],'revision':r['revision'],'action':action}
        if action=='link':
            t=r['candidates'][0]; d.update(target_id=t['id'],target_revision=t['revision'])
        return d

    def test_link_preserves_metadata_and_identity(self):
        self.sync(page([self.incoming()]))
        d=self.decision(); tid=d['target_id']
        with patch.object(p,'call',side_effect=AssertionError('network forbidden')):
            self.assertEqual(self.post('backfill/resolve',d).status_code,200)
        self.assertEqual(self.queued(),[])
        self.assertEqual(len(self.txs()),2)
        row=next(t for t in self.txs() if t['id']==tid)
        self.assertEqual((row['category'],row['external_key']),('Groceries','plaid:i1:historical'))
        self.sync(page(modified=[self.incoming(amount=7)]))
        row=next(t for t in self.txs() if t['id']==tid)
        self.assertEqual((row['amount'],row['category']),(-700,'Groceries'))
        self.sync(page([self.incoming(transaction_id='another')]))
        self.assertEqual(len(self.queued()),1)
        with m.db() as c: self.assertEqual(c.execute('SELECT COUNT(*) FROM plaid_backfill_resolution').fetchone()[0],1)

    def test_separate_and_repeated_sync(self):
        self.sync(page([self.incoming()]))
        d=self.decision('separate')
        self.assertEqual(self.post('backfill/resolve',d).status_code,200)
        self.assertEqual(self.post('backfill/resolve',d).status_code,409)
        self.sync(page([self.incoming()]))
        self.assertEqual(len(self.txs()),3)
        self.assertEqual(self.queued(),[])

    def test_stale_held_rejected(self):
        self.sync(page([self.incoming()]))
        d=self.decision()
        self.sync(page(modified=[self.incoming(amount=6)]))
        self.assertEqual(self.post('backfill/resolve',d).status_code,409)
        self.assertEqual(len(self.queued()),1)

    def test_changed_metadata_rejected(self):
        self.sync(page([self.incoming()]))
        d=self.decision()
        with m.db() as c: c.execute('UPDATE transactions SET note=? WHERE id=?',('changed',d['target_id']))
        self.assertEqual(self.post('backfill/resolve',d).status_code,409)
        self.assertEqual(len(self.txs()),2)

    def test_no_nonexact_candidates(self):
        self.sync(page([self.incoming(amount=6)]))
        self.assertEqual(self.review()['candidates'],[])
        d=self.decision('separate');d.update(action='link',target_id=2,target_revision='a'*64)
        self.assertEqual(self.post('backfill/resolve',d).status_code,409)

    def test_removal_and_reappearance_after_link(self):
        self.sync(page([self.incoming()]))
        d=self.decision(); self.assertEqual(self.post('backfill/resolve',d).status_code,200)
        self.sync(page(removed=[{'transaction_id':'historical'}]))
        self.assertEqual(len(self.txs()),1)
        self.sync(page([self.incoming()]))
        self.assertEqual(len(self.txs()),2)
        self.assertEqual(self.queued(),[])

    def test_local_workspace_refused(self):
        m.SANDBOX=False
        self.assertEqual(self.c.get('/api/plaid/backfill/next').status_code,403)
        self.assertEqual(self.post('backfill/resolve',{'external_key':'x','revision':'a'*64,'action':'separate'}).status_code,403)
