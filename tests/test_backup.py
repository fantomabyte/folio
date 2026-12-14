import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from cryptography.fernet import Fernet
import backup as b


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old_umask = os.umask(0o077)
        self.addCleanup(os.umask, self.old_umask)
        (self.root / 'data').mkdir()
        self.key = Fernet.generate_key()
        (self.root / b.FILES[0]).write_text('export PLAID_CLIENT_ID=synthetic\n')
        (self.root / b.FILES[1]).write_bytes(self.key)
        self.conn = sqlite3.connect(self.root / b.FILES[2])
        self.addCleanup(self.conn.close)
        self.conn.executescript('CREATE TABLE accounts(id); CREATE TABLE transactions(id); CREATE TABLE audit(id); CREATE TABLE plaid_items(token); INSERT INTO accounts VALUES(1);')
        self.conn.execute('INSERT INTO plaid_items VALUES(?)', (Fernet(self.key).encrypt(b'access-production-fake'),))
        self.conn.commit()
        self.password = 'synthetic-backup-passphrase'

    def test_roundtrip(self):
        files = b.snapshot(self.root)
        bundle = b.encrypt(files, self.password)
        self.assertNotIn(self.key, bundle)
        recovered, stats = b.decrypt(bundle, self.password)
        self.assertEqual(files, recovered)
        self.assertEqual(stats['connections'], 1)
        target = self.root / 'recovery'
        b.restore(recovered, target)
        self.assertEqual((target / b.FILES[1]).read_bytes(), self.key)
        self.assertEqual((target / b.FILES[0]).stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            b.restore(recovered, target)

    def test_wrong_password_and_corruption(self):
        bundle = b.encrypt(b.snapshot(self.root), self.password)
        with self.assertRaises(ValueError):
            b.decrypt(bundle, 'wrong-password')
        with self.assertRaises(ValueError):
            b.decrypt(bundle[:-1] + bytes([bundle[-1] ^ 1]), self.password)

    def test_mismatched_key(self):
        files = b.snapshot(self.root)
        files[b.FILES[1]] = Fernet.generate_key()
        with self.assertRaises(ValueError):
            b.validate(files)

    def test_private_permissions(self):
        (self.root / b.FILES[0]).chmod(0o644)
        with self.assertRaises(ValueError):
            b.snapshot(self.root)

    def test_wal_snapshot(self):
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute('INSERT INTO transactions VALUES(1)')
        self.conn.commit()
        self.assertEqual(b.validate(b.snapshot(self.root))['transactions'], 1)
