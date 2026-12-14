import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scheduled_backup as s
import test_backup


class ScheduledBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.old = os.umask(0o077)
        self.addCleanup(os.umask, self.old)

    def auto(self, day):
        p = self.directory / f'folio-auto-202612{day:02}T020000000000Z.folio-backup'
        p.write_bytes(b'fixture')
        return p

    def test_retention_only_automatic(self):
        a,b,c = [self.auto(d) for d in (1,2,3)]
        manual = self.directory / 'folio-live-20261201T020000000000Z.folio-backup'
        manual.write_bytes(b'manual')
        other = self.directory / 'other.txt'; other.write_text('keep')
        self.assertEqual(s.prune(self.directory, 2, c), 1)
        self.assertFalse(a.exists()); self.assertTrue(b.exists() and c.exists() and manual.exists() and other.exists())

    def test_retention_preserves_new_if_clock_changes(self):
        new,old,latest = [self.auto(d) for d in (1,2,3)]
        s.prune(self.directory, 2, new)
        self.assertTrue(new.exists() and latest.exists()); self.assertFalse(old.exists())

    def test_symlink_not_pruned(self):
        target = self.directory / 'target'; target.write_bytes(b'keep')
        link = self.directory / 'folio-auto-20261201T020000000000Z.folio-backup'; link.symlink_to(target)
        self.auto(2); new = self.auto(3)
        s.prune(self.directory, 2, new)
        self.assertTrue(link.is_symlink() and target.exists())

    def test_missing_credential_fails(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError): s.credential()

    def test_credential_preserves_exact_bytes(self):
        p = self.directory / 'folio-backup-passphrase'; p.write_bytes(b' a long test password ')
        with patch.dict(os.environ, {'CREDENTIALS_DIRECTORY':str(self.directory)}):
            self.assertEqual(s.credential(), ' a long test password ')

    def test_failed_verification_does_not_prune(self):
        old = self.auto(1)
        with patch.object(s.backup,'snapshot',return_value={}), patch.object(s.backup,'encrypt',return_value=b'bad'), patch.object(s.backup,'decrypt',side_effect=ValueError('bad')):
            with self.assertRaises(ValueError): s.run(self.directory,self.directory,'a long password!',2)
        self.assertTrue(old.exists()); self.assertEqual(list(self.directory.glob('*.partial')),[])

    def test_successful_real_bundle(self):
        fixture = test_backup.BackupTests('test_roundtrip'); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        path,stats,removed=s.run(fixture.root,self.directory,fixture.password,2)
        self.assertEqual(stats['connections'],1)
        self.assertEqual(removed,0)
        self.assertEqual(s.backup.decrypt(path.read_bytes(),fixture.password)[1],stats)
