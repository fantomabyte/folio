"""RC acceptance checks against synthetic records, never production data."""
from pathlib import Path
from contextlib import closing
import re
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import app
import backup
import folio_auth
import push

ROOT = Path(__file__).resolve().parents[1]


class ReleaseCandidateTests(unittest.TestCase):
    def test_release_tags_and_shell_syntax(self):
        script = ROOT / 'deploy/pi-upgrade-release.sh'
        subprocess.run(['bash', '-n', str(script)], check=True)
        pattern = re.search(r"^release_pattern='([^']+)'$", script.read_text(), re.M)[1]
        for tag in ('v0.7.0-rc.1', 'v0.7.0-beta.27', 'v0.7.0-alpha.1', 'v0.7.0'):
            self.assertEqual(subprocess.run(['bash', '-c', '[[ $1 =~ $2 ]]', '_', tag, pattern]).returncode, 0)
        for tag in ('v0.7.0-rc', 'v0.7.0-rc.1/other', 'v0.7.0-rc.1;echo', '-rc.1', 'main'):
            self.assertNotEqual(subprocess.run(['bash', '-c', '[[ $1 =~ $2 ]]', '_', tag, pattern]).returncode, 0)

    def test_release_version_and_asset_cache_keys(self):
        version = app.app.version
        self.assertRegex(version, r'^\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?$')
        for path in ('static/index.html', 'unlock.html'):
            html = (ROOT / path).read_text()
            self.assertTrue(re.findall(r'\?v=([^"]+)', html))
            self.assertEqual(set(re.findall(r'\?v=([^"]+)', html)), {version})

    def test_latest_workspace_backup_restores_reports_and_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data').mkdir(mode=0o700)
            db = root / backup.FILES[2]
            key = Fernet.generate_key()
            (root / backup.FILES[0]).write_text('export PLAID_CLIENT_ID=synthetic\n')
            (root / backup.FILES[1]).write_bytes(key)
            with patch.multiple(app, DB=db, LIVE=False, DEMO=False, SANDBOX=False):
                app.init()
                client = TestClient(app.app)
                with app.db() as c:
                    folio_auth.ensure(c)
                    c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Checking','cash',50000)")
                    c.execute("INSERT INTO transactions(id,account_id,posted,merchant,amount,category) VALUES(1,1,'2026-12-15','Test shop',-10000,'Shopping')")
                    c.execute("INSERT INTO plaid_items(item_id,institution,token) VALUES('fixture','Test bank',?)",
                              (Fernet(key).encrypt(b'access-production-synthetic'),))
                    c.execute("INSERT INTO folio_passkeys VALUES(?,?,?,?)",(b'fixture',b'fixture-key',0,'https://test.invalid'))
                    identity = push.encode(push.public(push.identity(c)))
                    sub = push.Subscription(endpoint=push.ORIGIN+'/fixture',email='test@example.org',key=identity,auth=push.encode(bytes(16)))
                    c.execute("INSERT INTO push_device(endpoint,config,seen) VALUES(?,?,?)",(sub.endpoint,sub.model_dump_json(),'["fixture"]'))
                    c.execute("INSERT INTO alert_state VALUES(?,?)",('a'*64,'dismiss'))
                client.put('/api/transactions/1/splits',json={'expected_amount':-10000,'parts':[
                    {'amount':-4000,'category':'Groceries'},{'amount':-6000,'category':'Shopping'}]}).raise_for_status()
                client.put('/api/alerts/settings',json={'lead':7,'muted':['connection']}).raise_for_status()
                client.post('/api/insights/tracker',json=dict(name='Reserve',kind='Savings',balance=10000,target=50000,monthly=5000,apr=0,extra=0)).raise_for_status()
                report = client.get('/api/insights?day=2026-12-30').json()
                prefs = client.get('/api/alerts?as_of=2026-12-30').json()
                tables=['accounts','transactions','tx_splits','audit','plaid_items','folio_passkeys','push_identity','push_device','alert_preferences','alert_state','insight_trackers']
                with app.db() as c:
                    before = {t:[tuple(r) for r in c.execute('SELECT * FROM '+t)] for t in tables}
                # Keep WAL open while taking a real SQLite snapshot.
                with closing(sqlite3.connect(db)) as writer:
                    writer.execute('PRAGMA journal_mode=WAL')
                    writer.execute("INSERT INTO meta VALUES('rc-fixture','committed')")
                    writer.commit()
                    bundle = backup.encrypt(backup.snapshot(root),'synthetic-test-passphrase')
                files,stats = backup.decrypt(bundle,'synthetic-test-passphrase')
                self.assertEqual(stats,dict(accounts=1,transactions=1,connections=1))
                dest = root / 'recovery'
                backup.restore(files,dest)
            with patch.multiple(app, DB=dest/backup.FILES[2], LIVE=False, DEMO=False, SANDBOX=False):
                app.init()
                with app.db() as c:
                    self.assertEqual({t:[tuple(r) for r in c.execute('SELECT * FROM '+t)] for t in tables},before)
                    self.assertEqual(push.encode(push.public(push.identity(c))),identity)
                    self.assertEqual(c.execute("SELECT value FROM meta WHERE key='rc-fixture'").fetchone()[0],'committed')
                self.assertEqual(client.get('/api/insights?day=2026-12-30').json(),report)
                self.assertEqual(client.get('/api/alerts?as_of=2026-12-30').json(),prefs)
