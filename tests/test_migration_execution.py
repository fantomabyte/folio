import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

import migration as m
from migration_execution import (apply_stage, copy_stage, fingerprint, new_stage,
                                 rollback_stage, stage_connection)
from migration_review import triage
from test_migration import row
from test_migration_review import report
from test_migration_rehearsal import SCHEMA


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = sqlite3.connect(':memory:')
        self.addCleanup(self.source.close)
        self.source.executescript(SCHEMA + "CREATE TABLE plaid_items(token); INSERT INTO plaid_items VALUES('secret');")
        self.accounts,self.txs = m.read_snapshot(self.source)
        self.path = Path(self.temp.name)/'migration-stage-test.sqlite3'
        self.before = fingerprint(self.source)
        old = dict(posted='2020-01-01',original_date='2020-01-01',tax_deductible='Yes')
        rows = [row(),row(line=3,**old),row(line=4,source_id='b',**old),row(line=5,posted='2019-01-01',original_date='2019-01-01')]
        self.report = report(m.make_plan(rows,self.accounts,self.txs,{'a':1,'b':1}))
        self.review = triage(self.report)

    def create(self, pairs=False):
        return new_stage(self.path,self.source,self.report,self.review,pairs)

    def test_conservative_persists_source_and_deferred_rows(self):
        result = self.create()
        self.assertEqual((result['historical_insertions'],result['exact_matches'],result['deferred_source_rows']),(1,1,2))
        with closing(stage_connection(self.path)) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources').fetchone()[0],4)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM rm_sources WHERE disposition='deferred'").fetchone()[0],2)
            self.assertEqual(c.execute('SELECT category FROM transactions WHERE id=1').fetchone()[0],'Groceries')
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='plaid_items'").fetchone()[0],0)
        self.assertEqual(fingerprint(self.source),self.before)
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)

    def test_conditional_pairs_preserve_both_sources(self):
        result = self.create(True)
        self.assertEqual((result['historical_insertions'],result['conditional_pairs'],result['source_rows_preserved']),(2,1,4))
        with closing(stage_connection(self.path)) as c:
            rows = c.execute('SELECT tx_id,source_json FROM rm_sources WHERE line IN (3,4)').fetchall()
            self.assertEqual(rows[0][0],rows[1][0])
            self.assertIn('Yes',rows[1][1])

    def test_rollback_after_reopen_and_retains_audit(self):
        self.create(True)
        with closing(stage_connection(self.path)) as c:
            result = rollback_stage(c)
            self.assertEqual((result['historical_rows_removed'],result['metadata_rows_restored']),(2,1))
            self.assertEqual(fingerprint(c),self.before)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources').fetchone()[0],4)
            self.assertEqual(c.execute('SELECT status FROM rm_batch').fetchone()[0],'rolled_back')
            with self.assertRaises(ValueError): rollback_stage(c)

    def test_repeated_apply_refused(self):
        self.create()
        with closing(stage_connection(self.path)) as c:
            before = fingerprint(c)
            with self.assertRaises(ValueError): apply_stage(c,self.report,self.review)
            self.assertEqual(fingerprint(c),before)
        with self.assertRaises(FileExistsError): self.create()

    def test_rollback_refuses_changed_data(self):
        self.create()
        with closing(stage_connection(self.path)) as c:
            c.execute("UPDATE transactions SET note='later edit' WHERE id=1")
            c.commit()
            before = fingerprint(c)
            with self.assertRaises(ValueError): rollback_stage(c)
            self.assertEqual(fingerprint(c),before)

    def test_real_workspace_refused(self):
        p = Path(self.temp.name)/'live.sqlite3'
        with closing(sqlite3.connect(p)) as c:
            self.source.backup(c)
        with closing(stage_connection(p)) as c:
            with self.assertRaises(ValueError): apply_stage(c,self.report,self.review)
            with self.assertRaises(ValueError): rollback_stage(c)

    def test_failed_apply_does_not_leave_stage(self):
        self.review['summary']['source_transactions'] = 999
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.path.exists())
        self.assertEqual(fingerprint(self.source),self.before)

    def test_existing_metadata_conflict_is_atomic(self):
        self.source.execute("UPDATE transactions SET note='keep' WHERE id=1")
        self.source.commit()
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.path.exists())

    def test_rollback_refuses_changed_account_balance(self):
        self.create()
        with closing(stage_connection(self.path)) as c:
            c.execute('UPDATE accounts SET balance=0')
            c.commit()
            with self.assertRaises(ValueError): rollback_stage(c)

    def decision_document(self, actions):
        mapping = {'sources': [{'source_id': k, 'target_id': 1} for k in ('a', 'b')]}
        document = {'mode': 'REVIEW_DECISIONS_ONLY', 'preview_digest': m.digest(self.report),
                    'review_digest': m.digest(self.review), 'mapping_digest': m.digest(mapping),
                    'decisions': actions}
        return mapping, document

    def test_saved_pair_is_applied_and_audited(self):
        mapping, doc = self.decision_document({'3': {'action': 'approve_pair', 'note': 'Verified'}})
        result = new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
        self.assertEqual((result['historical_insertions'], result['conditional_pairs']), (2, 1))
        with closing(stage_connection(self.path)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM rm_sources WHERE disposition='approved_alias'").fetchone()[0], 1)
            import json
            self.assertEqual(json.loads(c.execute('SELECT document_json FROM rm_decision_document').fetchone()[0]), doc)
            rollback_stage(c)
            self.assertEqual(fingerprint(c), self.before)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_decision_document').fetchone()[0], 1)

    def test_saved_defer_or_keep_separate_does_not_insert(self):
        for action in ('defer', 'keep_separate'):
            with self.subTest(action=action):
                mapping, doc = self.decision_document({'3': {'action': action, 'note': 'Review later'}})
                result = new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
                self.assertEqual((result['historical_insertions'], result['conditional_pairs'], result['deferred_source_rows']), (1, 0, 2))
                self.path.unlink()

    def test_empty_saved_decisions_do_not_approve_pairs(self):
        mapping, doc = self.decision_document({})
        result = new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
        self.assertEqual(result['conditional_pairs'], 0)

    def test_saved_decisions_reject_stale_digests(self):
        for field in ('preview_digest', 'review_digest', 'mapping_digest'):
            with self.subTest(field=field):
                mapping, doc = self.decision_document({})
                doc[field] = 'stale'
                with self.assertRaises(ValueError):
                    new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
                self.assertFalse(self.path.exists())

    def test_saved_decisions_reject_unknown_group_or_bad_action(self):
        for actions in ({'999': {'action': 'approve_pair', 'note': ''}},
                        {'3': {'action': 'delete', 'note': ''}},
                        {'3': {'action': 'keep_separate', 'note': ' '}}):
            mapping, doc = self.decision_document(actions)
            with self.assertRaises(ValueError):
                new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
            self.assertFalse(self.path.exists())

    def test_saved_decisions_cannot_mix_with_hypothetical_all_pairs(self):
        mapping, doc = self.decision_document({})
        with self.assertRaises(ValueError):
            new_stage(self.path, self.source, self.report, self.review, True, mapping=mapping, decisions=doc)
        self.assertFalse(self.path.exists())

    def test_selected_rehearsal_matches_saved_decision_stage(self):
        from migration_rehearsal import rehearsal
        from migration_review import approved_decisions
        mapping, doc = self.decision_document({'3': {'action': 'approve_pair', 'note': ''}})
        self.source.row_factory = sqlite3.Row
        expected = rehearsal(self.source, self.report, self.review, approved=approved_decisions(self.report, self.review, mapping, doc))
        result = new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
        self.assertTrue(all(result[k] == v for k, v in expected.items() if k != 'rollback_check'))

    def test_saved_decisions_reject_manual_group_approval(self):
        self.report = report(m.make_plan([row(line=2, amount=-999)], self.accounts, self.txs, {'a':1}))
        self.review = triage(self.report)
        self.assertEqual(self.review['groups'][0]['kind'], 'manual_review')
        mapping, doc = self.decision_document({'2': {'action': 'approve_pair', 'note': ''}})
        with self.assertRaises(ValueError):
            new_stage(self.path, self.source, self.report, self.review, mapping=mapping, decisions=doc)
        self.assertFalse(self.path.exists())
