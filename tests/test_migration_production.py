import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
import backup
import migration as m
import migration_production as p
from migration_rehearsal import copy_to_memory, current_preview
from migration_review import triage
from migration_execution import fingerprint
from test_migration_rehearsal import SCHEMA


class ProductionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.private = self.root/'data'/'imports'
        self.private.mkdir(parents=True)
        self.live = self.root/backup.FILES[2]
        key = Fernet.generate_key()
        (self.root/backup.FILES[0]).write_text('synthetic settings')
        (self.root/backup.FILES[1]).write_bytes(key)
        with closing(sqlite3.connect(self.live)) as c:
            c.executescript(SCHEMA)
            for name in p.PROTECTED:
                if name not in ('accounts','plaid_accounts','plaid_removed','plaid_items'):
                    c.execute(f'CREATE TABLE {name}(id INTEGER PRIMARY KEY)')
            c.execute('CREATE TABLE plaid_items(item_id TEXT PRIMARY KEY, token BLOB, cursor TEXT)')
            c.execute('INSERT INTO plaid_items VALUES(?,?,?)',('i',Fernet(key).encrypt(b'access-production-fake'),'cursor'))
            c.commit()
        self.csv = self.private/'rocketmoney.csv'
        self.csv.write_text('Date,Account Name,Institution Name,Name,Amount,Category\n2026-12-01,Card,Bank,Market,12.34,Groceries\n2020-01-01,Card,Bank,Old,3.21,Other\n2026-12-02,Card,Bank,Unmatched,9.99,Other\n')
        groups,_ = m.parse_csv(self.csv)
        with closing(copy_to_memory(self.live)) as c:
            self.mapping = m.mapping_template(groups,m.read_snapshot(c)[0])
            self.mapping['sources'][0]['target_id'] = 1
            self.report = current_preview(c,self.csv,self.mapping)
            self.review = triage(self.report)
            self.decisions = {'mode':'REVIEW_DECISIONS_ONLY','preview_digest':m.digest(self.report),'review_digest':m.digest(self.review),'mapping_digest':m.digest(self.mapping),'decisions':{}}
            self.before = fingerprint(c)
            self.protected = p.protected_state(c)
            self.expected,self.token = p.prepare(c,*self.inputs())
        self.directory = self.root/'backups'
        self.password = 'synthetic-backup-passphrase'

    def inputs(self):
        return self.csv,self.mapping,self.report,self.review,self.decisions

    def run_apply(self, token=None):
        return p.apply(self.root,self.private,*self.inputs(),token or self.token,self.directory,self.password)

    def assert_unchanged(self):
        with closing(copy_to_memory(self.live)) as c:
            self.assertEqual(fingerprint(c),self.before)
            self.assertEqual(p.protected_state(c),self.protected)
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='rm_batch'").fetchone())

    def test_plan_read_only(self):
        self.assertEqual(self.expected['historical_insertions'],1)
        self.assert_unchanged()

    def test_production_and_verified_backup(self):
        result,dest = self.run_apply()
        self.assertEqual(result['transactions_after'],2)
        self.assertEqual(result['deferred_source_rows'],1)
        with closing(copy_to_memory(self.live)) as c:
            self.assertEqual(p.protected_state(c),self.protected)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rm_sources').fetchone()[0],3)
            self.assertEqual(c.execute('SELECT category FROM transactions WHERE id=1').fetchone()[0],'Groceries')
        files,stats = backup.decrypt(dest.read_bytes(),self.password)
        self.assertEqual(stats['transactions'],1)
        with closing(sqlite3.connect(':memory:')) as c:
            c.deserialize(files[backup.FILES[2]])
            self.assertEqual(fingerprint(c),self.before)
        with self.assertRaises(ValueError): self.run_apply()

    def test_wrong_confirmation(self):
        with self.assertRaises(ValueError): self.run_apply('wrong')
        self.assert_unchanged()
        self.assertFalse(self.directory.exists())

    def test_backup_failure_rolls_back(self):
        with patch.object(p,'create_verified_backup',side_effect=ValueError('test failure')):
            with self.assertRaises(ValueError): self.run_apply()
        self.assert_unchanged()

    def test_transfer_failure_after_writes_rolls_back(self):
        transfer = p.transfer
        def fail(*args):
            transfer(*args)
            raise ValueError('test failure')
        with patch.object(p,'transfer',side_effect=fail):
            with self.assertRaises(ValueError): self.run_apply()
        self.assert_unchanged()
        self.assertEqual(len(list(self.directory.glob('*.folio-backup'))),1)

    def test_wal_production(self):
        with closing(sqlite3.connect(self.live)) as c:
            c.execute('PRAGMA journal_mode=WAL')
        result,_ = self.run_apply()
        self.assertEqual(result['transactions_after'],2)
