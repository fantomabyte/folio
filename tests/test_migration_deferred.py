import copy
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

import backup
import migration_deferred as d
from migration_rehearsal import copy_to_memory
from migration_execution import fingerprint
from migration_review import row_operations
import test_migration_production as fixtures


class DeferredTests(unittest.TestCase):
    setUp = fixtures.ProductionTests.setUp
    inputs = fixtures.ProductionTests.inputs
    run_apply = fixtures.ProductionTests.run_apply

    def start(self):
        self.run_apply()
        self.group = self.review['groups'][0]
        self.key = str(self.group['lines'][0])
        self.document = copy.deepcopy(self.decisions)
        self.document['decisions'][self.key] = {'action':'resolve_rows','note':'Verified distinct', 'rows':{str(line):'insert' for line in self.group['lines']}}

    def arguments(self, document=None):
        return self.mapping,self.report,self.review,self.document if document is None else document

    def prepare(self, document=None):
        with closing(copy_to_memory(self.live)) as c:
            before = fingerprint(c)
            result,token = d.plan(c,*self.arguments(document))
            self.assertEqual(fingerprint(c),before)
            return result,token

    def commit(self, token):
        return d.apply(self.root,*self.arguments(),token,self.directory,self.password)

    def test_followup_plan_commit_and_repeat(self):
        self.start()
        result,token = self.prepare()
        self.assertEqual((result['historical_insertions'],result['deferred_before'],result['deferred_after']),(1,1,0))
        result,path = self.commit(token)
        self.assertEqual(result['transactions_after'],3)
        files,stats = backup.decrypt(path.read_bytes(),self.password)
        self.assertEqual(stats['transactions'],2)
        with closing(copy_to_memory(self.live)) as c:
            self.assertEqual(d.protected_state(c),self.protected)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources WHERE tx_id IS NOT NULL').fetchone()[0],3)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_deferred_changes').fetchone()[0],1)
        again,new = self.prepare()
        self.assertEqual(again['source_rows_resolved'],0)
        with self.assertRaises(ValueError): self.commit(new)

    def test_refuses_change_of_applied_decisions(self):
        self.start()
        _,token = self.prepare()
        self.commit(token)
        self.document['decisions'].clear()
        with self.assertRaises(ValueError): self.prepare()

    def test_refuses_stale_confirmation(self):
        self.start()
        _,token = self.prepare()
        with closing(sqlite3.connect(self.live)) as c:
            c.execute("UPDATE transactions SET note='later edit' WHERE id=1")
            c.commit()
        with self.assertRaises(ValueError): self.commit(token)
        with closing(copy_to_memory(self.live)) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],2)

    def test_new_bank_candidate_blocks_stale_review(self):
        self.start()
        with closing(sqlite3.connect(self.live)) as c:
            c.execute("INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags,external_key) VALUES(1,'2026-12-02','Unmatched',-999,'Other','','','','plaid:i:new')")
            c.commit()
        with self.assertRaisesRegex(ValueError,'candidate'): self.prepare()

    def test_atomic_failure_after_writes(self):
        self.start()
        _,token = self.prepare()
        original = d.execute
        def fail(c,*args):
            result = original(c,*args)
            if c.execute('PRAGMA database_list').fetchone()[2]:
                raise ValueError('synthetic failure')
            return result
        with patch.object(d,'execute',side_effect=fail):
            with self.assertRaises(ValueError): self.commit(token)
        with closing(copy_to_memory(self.live)) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],2)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources WHERE tx_id IS NULL').fetchone()[0],1)
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='rm_deferred_runs'").fetchone())

    def test_no_initial_import(self):
        self.document = self.decisions
        with self.assertRaises(ValueError): self.prepare()

    def test_explicit_strong_pair_keep_separate(self):
        self.start()
        group = dict(self.group,kind='strong_alias_pair_proposal')
        choices = {str(line):'insert' for line in group['lines']}
        primary,aliases,deferred = row_operations(group,choices)
        self.assertEqual(len(primary),len(group['lines']))
        self.assertFalse(aliases or deferred)
