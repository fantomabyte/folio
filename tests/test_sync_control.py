"""Offline tests for sync monitoring and opt-in scheduling."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
import app as m
import plaid_sync as p
from test_plaid import ACCOUNT, TX, page


class SyncControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in ('DB', 'DEMO', 'SANDBOX', 'LIVE'):
            self.addCleanup(setattr, m, name, getattr(m, name))
        self.addCleanup(setattr, p, 'PRODUCTION', p.PRODUCTION)
        m.DB = Path(tmp.name) / 'sandbox.sqlite3'
        m.DEMO, m.SANDBOX, m.LIVE = False, True, False
        p.PRODUCTION = False
        env = patch.dict(os.environ, {'PLAID_CLIENT_ID': 'fake', 'PLAID_SECRET': 'fake', 'FOLIO_AUTO_SYNC_MINUTES': '0'})
        env.start()
        self.addCleanup(env.stop)
        m.init()
        self.c = TestClient(m.app)
        self.add_item('i1')
        # Fail closed if a test forgets to mock the provider.
        blocked = patch.object(p, 'urlopen', side_effect=AssertionError('Unexpected network request'))
        blocked.start()
        self.addCleanup(blocked.stop)

    def add_item(self, item):
        with m.db() as c:
            c.execute('INSERT INTO plaid_items(item_id,institution,token) VALUES(?,?,?)', (item, 'Test Bank '+item, p.cipher(m.DB).encrypt(('access-sandbox-fake-'+item).encode())))

    def status(self):
        return self.c.get('/api/plaid/status').json()

    def test_existing_workspace_migration(self):
        with m.db() as c:
            c.execute('DROP TABLE plaid_sync_status')
            c.execute("UPDATE plaid_items SET cursor='original' WHERE item_id='i1'")
        m.init()
        m.init()
        self.assertIsNone(self.status()['items'][0]['attempted_at'])
        with m.db() as c:
            self.assertEqual(c.execute('SELECT cursor FROM plaid_items').fetchone()[0], 'original')

    def test_failed_sync_preserves_success_and_records_error(self):
        with patch.object(p, 'call', side_effect=[{'accounts':[ACCOUNT]}, page([TX], cursor='original')]):
            self.assertEqual(self.c.post('/api/plaid/sync/i1', json={}).status_code, 200)
        before = self.status()['items'][0]
        with patch.object(p, 'call', side_effect=p.PlaidError('ITEM_LOGIN_REQUIRED')):
            self.assertEqual(self.c.post('/api/plaid/sync/i1', json={}).status_code, 502)
        after = self.status()['items'][0]
        self.assertEqual(after['synced_at'], before['synced_at'])
        self.assertIsNotNone(after['attempted_at'])
        self.assertEqual(after['error_code'], 'ITEM_LOGIN_REQUIRED')
        with m.db() as c:
            self.assertEqual(c.execute('SELECT cursor FROM plaid_items').fetchone()[0], 'original')
        with patch.object(p, 'call', side_effect=[{'accounts':[ACCOUNT]}, page(cursor='new')]):
            self.assertEqual(self.c.post('/api/plaid/sync/i1', json={}).status_code, 200)
        self.assertIsNone(self.status()['items'][0]['error_code'])

    def test_sync_all_partial_success(self):
        self.add_item('i2')
        with patch.object(p, 'call', side_effect=[p.PlaidError('ITEM_LOGIN_REQUIRED'), {'accounts':[ACCOUNT]}, page([TX])]) as call:
            result = self.c.post('/api/plaid/sync-all', json={}).json()
        self.assertEqual((result['succeeded'], result['failed']), (1, 1))
        self.assertEqual([r['status'] for r in result['results']], ['error', 'ok'])
        self.assertEqual([x.args[0] for x in call.call_args_list], ['/accounts/get', '/accounts/get', '/transactions/sync'])
        self.assertEqual(self.status()['items'][0]['error_code'], 'ITEM_LOGIN_REQUIRED')

    def test_error_message_sanitized(self):
        with patch.object(p, 'call', side_effect=p.PlaidError('sensitive detail not for display')):
            r = self.c.post('/api/plaid/sync/i1', json={})
        self.assertEqual(r.json()['detail'], 'Plaid: LOCAL_SYNC_ERROR')
        self.assertEqual(self.status()['items'][0]['error_code'], 'LOCAL_SYNC_ERROR')

    def test_auto_pauses_failure_and_skips_recent_manual_sync(self):
        self.add_item('i2')
        self.add_item('i3')
        with m.db() as c:
            c.execute("INSERT INTO plaid_sync_status VALUES('i1',CURRENT_TIMESTAMP,'ITEM_LOGIN_REQUIRED')")
            c.execute("UPDATE plaid_items SET synced_at=CURRENT_TIMESTAMP WHERE item_id='i2'")
        with patch.dict(os.environ, {'FOLIO_AUTO_SYNC_MINUTES':'360'}), patch.object(p, 'call', side_effect=[{'accounts':[ACCOUNT]}, page([TX])]) as call:
            result = p.automatic_job(m.db, m.DB, m.init, live=False, sandbox=True)
            self.assertEqual(self.status()['auto_sync_minutes'], 360)
        self.assertEqual([r['status'] for r in result['results']], ['paused','recent','ok'])
        self.assertEqual(call.call_count, 2)

    def test_auto_requires_enabled_workspace_and_trial_confirmation(self):
        with patch.object(p, 'call') as call:
            self.assertIsNone(p.automatic_job(m.db,m.DB,m.init,live=False,sandbox=True))
            with patch.dict(os.environ, {'FOLIO_AUTO_SYNC_MINUTES':'360','FOLIO_CONFIRM_FREE_TRIAL':'NO'}):
                self.assertIsNone(p.automatic_job(m.db,m.DB,m.init,live=False,sandbox=False))
                self.assertIsNone(p.automatic_job(m.db,m.DB,m.init,live=True,sandbox=False))
            call.assert_not_called()

    def test_interval_bounds(self):
        for raw in ('0','60','1440'):
            with patch.dict(os.environ, {'FOLIO_AUTO_SYNC_MINUTES':raw}):
                self.assertEqual(p.automatic_interval(), int(raw))
        for raw in ('','1','59','1441','abc','-1'):
            with patch.dict(os.environ, {'FOLIO_AUTO_SYNC_MINUTES':raw}):
                with self.assertRaises(RuntimeError):
                    p.automatic_interval()

    def test_scheduler_waits_then_runs_and_stops(self):
        stop = Mock()
        stop.wait.side_effect = [False, True]
        job = Mock()
        p.run_scheduler(stop, 60, job)
        job.assert_called_once_with()
        self.assertEqual([x.args for x in stop.wait.call_args_list], [(3600,), (3600,)])

    def test_manual_sync_all_requires_connected_mode(self):
        m.SANDBOX = False
        with patch.object(p,'call') as call:
            self.assertEqual(self.c.post('/api/plaid/sync-all',json={}).status_code,403)
            call.assert_not_called()
