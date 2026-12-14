import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import migration as m
from migration_center import ReviewStore
from migration_execution import new_stage, stage_connection, rollback_stage, fingerprint
from migration_rehearsal import rehearsal
from migration_review import triage, approved_decisions, manual_decisions
from test_migration import row
from test_migration_review import report
from test_migration_rehearsal import SCHEMA


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'migration-stage-manual.sqlite3'
        self.source = sqlite3.connect(':memory:')
        self.addCleanup(self.source.close)
        self.source.row_factory = sqlite3.Row
        self.source.executescript(SCHEMA + "UPDATE transactions SET note='Existing edit' WHERE id=1;")
        self.before = fingerprint(self.source)
        self.accounts, self.txs = m.read_snapshot(self.source)
        self.mapping = {'sources': [{'source_id': 'a', 'target_id': 1, 'institution': 'Bank', 'account': 'Card', 'mask': 'a'}], 'targets': [{'id': 1, 'name': 'Card'}]}

    def plan(self, rows):
        self.report = report(m.make_plan(rows, self.accounts, self.txs, {'a': 1}))
        self.review = triage(self.report)

    def document(self, choices):
        return {'mode': 'REVIEW_DECISIONS_ONLY', 'preview_digest': m.digest(self.report),
                'review_digest': m.digest(self.review), 'mapping_digest': m.digest(self.mapping),
                'decisions': {'2': {'action': 'resolve_rows', 'note': 'Verified manually', 'rows': choices}}}

    def stage(self, choices):
        doc = self.document(choices)
        expected = rehearsal(self.source, self.report, self.review,
                             approved=approved_decisions(self.report, self.review, self.mapping, doc),
                             manual=manual_decisions(self.review, doc))
        result = new_stage(self.path, self.source, self.report, self.review, mapping=self.mapping, decisions=doc)
        self.assertTrue(all(result[k] == v for k,v in expected.items() if k != 'rollback_check'))
        self.assertEqual(fingerprint(self.source), self.before)
        return result

    def test_manual_insert_and_duplicate_with_rollback(self):
        old = dict(posted='2020-01-01', original_date='2020-01-01')
        self.plan([row(**old), row(line=3, note='Other metadata', **old)])
        result = self.stage({'2': 'insert', '3': 'duplicate:2'})
        self.assertEqual((result['manual_insertions'],result['manual_duplicates'],result['source_rows_preserved']), (1,1,2))
        with closing(stage_connection(self.path)) as c:
            rows = c.execute('SELECT tx_id,source_json FROM rm_sources ORDER BY line').fetchall()
            self.assertEqual(rows[0][0],rows[1][0])
            self.assertIn('Other metadata',rows[1][1])
            self.assertEqual(rollback_stage(c)['historical_rows_removed'],1)
            self.assertEqual(fingerprint(c),self.before)

    def test_manual_link_preserves_metadata_and_defer(self):
        self.plan([row(),row(line=3,merchant='Other')])
        result = self.stage({'2':'link:1','3':'defer'})
        self.assertEqual((result['manual_links'],result['deferred_source_rows']),(1,1))
        with closing(stage_connection(self.path)) as c:
            self.assertEqual(c.execute('SELECT note,category FROM transactions WHERE id=1').fetchone()[:],('Existing edit','Uncategorized'))
            self.assertEqual(c.execute('SELECT disposition FROM rm_sources WHERE line=2').fetchone()[0],'manual_link_keep_folio')
            self.assertEqual(rollback_stage(c)['metadata_rows_restored'],0)
            self.assertEqual(fingerprint(c),self.before)

    def test_two_distinct_inserts_retained(self):
        old = dict(posted='2020-01-01', original_date='2020-01-01')
        self.plan([row(**old),row(line=3,**old)])
        self.assertEqual(self.stage({'2':'insert','3':'insert'})['manual_insertions'],2)
        with closing(stage_connection(self.path)) as c:
            self.assertEqual(c.execute('SELECT COUNT(DISTINCT tx_id) FROM rm_sources').fetchone()[0],2)

    def test_reject_double_claim_and_unknown_candidate(self):
        self.plan([row(),row(line=3,merchant='Other')])
        for choices in ({'2':'link:1','3':'link:1'},{'2':'link:99','3':'defer'}):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                new_stage(self.path,self.source,self.report,self.review,mapping=self.mapping,decisions=self.document(choices))
            self.assertFalse(self.path.exists())

    def test_reject_cycle_missing_and_deferred_reference(self):
        old = dict(posted='2020-01-01',original_date='2020-01-01')
        self.plan([row(**old),row(line=3,**old)])
        for choices in ({'2':'duplicate:3','3':'duplicate:2'},{'2':'duplicate:3','3':'defer'},{'2':'insert'}):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                approved_decisions(self.report,self.review,self.mapping,self.document(choices))

    def test_reject_stale_or_removed_link(self):
        self.plan([row()])
        self.source.execute('INSERT INTO plaid_removed VALUES(1)')
        self.source.commit()
        with self.assertRaises(ValueError):
            new_stage(self.path,self.source,self.report,self.review,mapping=self.mapping,decisions=self.document({'2':'link:1'}))
        self.assertFalse(self.path.exists())

    def test_manual_store_reopen_and_note(self):
        self.plan([row()])
        path = Path(self.tmp.name)/'decisions.json'
        store = ReviewStore(self.report,self.review,self.mapping,path)
        choice = self.document({'2':'link:1'})['decisions']['2']
        with self.assertRaises(ValueError): store.save('2',dict(choice,note=''))
        store.save('2',choice)
        reopened = ReviewStore(self.report,self.review,self.mapping,path)
        self.assertEqual(reopened.detail('2')['decision'],choice)
        self.assertEqual(reopened.overview()['manual_resolved'],1)

    def test_manual_duplicate_to_link_preserves_both(self):
        self.plan([row(),row(line=3,merchant='Other')])
        result = self.stage({'2':'link:1','3':'duplicate:2'})
        self.assertEqual((result['manual_links'],result['manual_duplicates'],result['historical_insertions']),(1,1,0))
        with closing(stage_connection(self.path)) as c:
            self.assertEqual(c.execute('SELECT COUNT(DISTINCT tx_id) FROM rm_sources').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources').fetchone()[0],2)
