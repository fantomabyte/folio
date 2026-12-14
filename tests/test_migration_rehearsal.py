import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from migration import read_snapshot
from migration_rehearsal import copy_to_memory, current_preview, rehearsal, validated_review
from migration_review import triage
from test_migration import row, tx
from test_migration_review import report
import migration as m

SCHEMA = '''CREATE TABLE accounts(id INTEGER PRIMARY KEY,name,institution,kind,balance);
CREATE TABLE plaid_accounts(local_id);
CREATE TABLE plaid_removed(tx_id);
CREATE TABLE transactions(id INTEGER PRIMARY KEY,account_id REFERENCES accounts(id),posted,merchant,amount,category,note,ignored,tags,external_key UNIQUE);
INSERT INTO accounts VALUES(1,'Card','Bank','credit',-20000);
INSERT INTO plaid_accounts VALUES(1);
INSERT INTO transactions VALUES(1,1,'2026-12-01','Market',-1234,'Uncategorized','','','','plaid:i:t');'''


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.executescript(SCHEMA)
        self.c.execute('PRAGMA foreign_keys=ON')
        self.accounts, self.txs = read_snapshot(self.c)

    def tearDown(self):
        self.c.close()

    def plan(self, rows):
        p = report(m.make_plan(rows,self.accounts,self.txs,{'a':1,'b':1}))
        return p, triage(p)

    def test_two_scenarios_and_rollback(self):
        old = dict(posted='2020-01-01',original_date='2020-01-01',tax_deductible='Yes',custom_name='Old')
        p,r = self.plan([row(),row(line=3,**old),row(line=4,source_id='b',**old),row(line=5,posted='2019-01-01',original_date='2019-01-01')])
        a = rehearsal(self.c,p,r)
        b = rehearsal(self.c,p,r,True)
        self.assertEqual((a['historical_insertions'],a['exact_matches'],a['deferred_source_rows']),(1,1,2))
        self.assertEqual((b['historical_insertions'],b['conditional_pairs'],b['source_rows_preserved']),(2,1,4))
        self.assertEqual(b['rollback_check'],'PASS')
        self.assertEqual(read_snapshot(self.c),(self.accounts,self.txs))

    def test_existing_metadata_not_overwritten(self):
        self.c.execute("UPDATE transactions SET note='Uncategorized' WHERE id=1")
        self.accounts,self.txs = read_snapshot(self.c)
        p,r = self.plan([row()])
        with self.assertRaisesRegex(ValueError,'metadata'):
            rehearsal(self.c,p,r)
        self.assertEqual(read_snapshot(self.c),(self.accounts,self.txs))

    def test_manual_repeats_deferred(self):
        p,r = self.plan([row(posted='2020-01-01',original_date='2020-01-01'),row(line=3,posted='2020-01-01',original_date='2020-01-01')])
        a = rehearsal(self.c,p,r,True)
        self.assertEqual((a['historical_insertions'],a['deferred_source_rows']),(0,2))

    def test_reject_modified_review(self):
        p,r = self.plan([row()])
        r['summary']['source_transactions'] = 99
        with self.assertRaises(ValueError): rehearsal(self.c,p,r)

    def test_disk_copy_and_no_disk_rehearsal(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'live.sqlite3'
            disk = sqlite3.connect(path)
            disk.executescript(SCHEMA)
            before = path.read_bytes()
            p,r = self.plan([row()])
            with self.assertRaises(ValueError): rehearsal(disk,p,r)
            memory = copy_to_memory(path)
            try:
                self.assertEqual(rehearsal(memory,p,r)['exact_matches'],1)
            finally:
                memory.close(); disk.close()
            self.assertEqual(path.read_bytes(),before)

    def test_recompute_rejects_stale_preview(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'test.csv'
            path.write_text('Date,Account Name,Institution Name,Name,Amount,Category\n2026-12-01,Card,Bank,Market,12.34,Groceries\n')
            groups,_ = m.parse_csv(path)
            mapping = m.mapping_template(groups,self.accounts)
            mapping['sources'][0]['target_id'] = 1
            p = current_preview(self.c,path,mapping)
            r = triage(p)
            self.assertEqual(validated_review(self.c,path,mapping,p,r),r)
            self.c.execute("UPDATE transactions SET category='Other' WHERE id=1")
            with self.assertRaisesRegex(ValueError,'stale'):
                validated_review(self.c,path,mapping,p,r)

    def test_unchanged_metadata_count(self):
        p,r = self.plan([row(category='Uncategorized')])
        a = rehearsal(self.c,p,r)
        self.assertEqual((a['exact_metadata_updates'],a['exact_metadata_unchanged']),(0,1))
