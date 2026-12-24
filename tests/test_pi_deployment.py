import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from starlette.requests import Request

import app
import backup
from deployment_security import configured_origin, request_origin
import test_backup


def load_deploy(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'deploy' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rep = load_deploy('replicate')
restore = load_deploy('pi_restore')
ORIGIN = 'https://pi-node1.example.ts.net:8443'


def req(headers, client='127.0.0.1'):
    return Request({'type':'http','scheme':'http','path':'/api/state','root_path':'','server':('127.0.0.1',8768),
                    'client':(client,1234),'headers':[(k.lower().encode(), v.encode()) for k,v in headers.items()]})


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        old = os.umask(0o077); self.addCleanup(os.umask,old)
        self.headers = {'host':'127.0.0.1:8768','x-forwarded-host':'pi-node1.example.ts.net:8443','x-forwarded-proto':'https'}

    def test_exact_https_origin(self):
        self.assertEqual(configured_origin(ORIGIN),ORIGIN)
        for bad in ('http://pi-node1.example.ts.net:8443','https://evil.com','https://pi-node1.example.ts.net:1234',ORIGIN+'/x','https://user@pi-node1.example.ts.net'):
            with self.assertRaises(ValueError): configured_origin(bad)

    def test_proxy_allowlist(self):
        self.assertEqual(request_origin(req(self.headers),True,ORIGIN),ORIGIN)
        self.assertEqual(request_origin(req(dict(self.headers,host='pi-node1.example.ts.net:8443')),True,ORIGIN),ORIGIN)
        self.assertIsNone(request_origin(req(self.headers,'100.64.0.1'),True,ORIGIN))
        self.assertIsNone(request_origin(req(self.headers),False,ORIGIN))
        self.assertIsNone(request_origin(req(self.headers),True,''))
        self.assertIsNone(request_origin(req(dict(self.headers,**{'x-forwarded-proto':'http'})),True,ORIGIN))
        self.assertIsNone(request_origin(req(dict(self.headers,**{'x-forwarded-host':'attacker.example.ts.net:8443'})),True,ORIGIN))
        self.assertIsNone(request_origin(req(dict(self.headers,**{'tailscale-funnel-request':'?1'})),True,ORIGIN))
        self.assertIsNone(request_origin(req({'host':'pi-node1.example.ts.net:8443'}),True,ORIGIN))

    def test_https_auth_and_origin(self):
        with patch.object(app,'LIVE',True), patch.object(app,'DEMO',False), patch.object(app,'SANDBOX',False), patch.object(app,'DB',self.root/'test.sqlite3'), patch.dict(os.environ,{'FOLIO_HTTPS_ORIGIN':ORIGIN,'FOLIO_LOCAL_PASSWORD':'synthetic-long-password'}):
            client=TestClient(app.app,client=('127.0.0.1',50000),headers=self.headers)
            self.assertEqual(client.get('/api/state').status_code,401)
            client.auth=('folio','synthetic-long-password')
            # A cached Basic credential must never override a locked HTTPS session.
            self.assertEqual(client.get('/api/state').status_code,401)
            login=client.post('/auth/password',json={'password':'synthetic-long-password'},headers={'Origin':ORIGIN})
            self.assertEqual(login.status_code,200)
            client.headers['cookie']='__Host-folio='+login.cookies['__Host-folio']
            response=client.get('/api/state')
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers['Strict-Transport-Security'],'max-age=31536000')
            self.assertEqual(client.post('/api/accounts',json={'name':'test'}).status_code,403)
            self.assertEqual(client.post('/api/accounts',json={'name':'test'},headers={'Origin':'https://evil.com'}).status_code,403)
            self.assertEqual(client.post('/api/accounts',json={'name':'test'},headers={'Origin':ORIGIN}).status_code,200)

    def fixture(self):
        f=test_backup.BackupTests('test_roundtrip'); f.setUp(); self.addCleanup(f.doCleanups)
        return f

    def test_review_backup_roundtrip(self):
        f=self.fixture(); d=f.root/'data'/'imports'; d.mkdir(mode=0o700)
        for name in ('rocketmoney.csv','account-map-v5.json','migration-preview-v5.json','migration-review-v1.json','migration-decisions-v1.json'):
            (d/name).write_bytes(b'synthetic private input')
        (d/'migration-stage-v2.sqlite3').write_bytes(b'not a recovery input')
        files=backup.snapshot(f.root)
        self.assertEqual(len(files),8)
        recovered,stats=backup.decrypt(backup.encrypt(files,f.password),f.password)
        self.assertEqual(recovered,files)
        dest=self.root/'new'; dest.mkdir()
        self.assertEqual(restore.restore_new(dest,recovered),stats)
        self.assertEqual((dest/'data/imports/rocketmoney.csv').read_bytes(),b'synthetic private input')
        self.assertFalse((dest/'data/imports/migration-stage-v2.sqlite3').exists())
        with self.assertRaises(ValueError): restore.restore_new(dest,recovered)

    def test_missing_review_refused(self):
        f=self.fixture(); dest=self.root/'new';dest.mkdir()
        with self.assertRaises(ValueError):restore.restore_new(dest,backup.snapshot(f.root))
        self.assertFalse((dest/'data').exists())

    def test_unknown_archive_paths_refused(self):
        f=self.fixture();files=backup.snapshot(f.root);files['data/imports/../../bad']=b'x'
        with self.assertRaises(ValueError):backup.encrypt(files,f.password)

    def test_review_symlink_refused(self):
        f=self.fixture();d=f.root/'data/imports';d.mkdir()
        (d/'rocketmoney.csv').symlink_to(f.root/'.env.live')
        with self.assertRaises(ValueError):backup.snapshot(f.root)

    def packet(self, name='folio-live-20261214T220000000000Z.folio-backup', payload=None):
        payload=rep.MAGIC+b'\0'*100 if payload is None else payload
        info={'name':name,'size':len(payload),'sha256':hashlib.sha256(payload).hexdigest()}
        return info,io.BytesIO(json.dumps(info).encode()+b'\n'+payload)

    def test_replication_idempotent(self):
        dest=self.root/'backups';info,stream=self.packet()
        self.assertEqual(rep.receive(stream,dest),info)
        self.assertEqual(rep.receive(self.packet()[1],dest),info)
        self.assertEqual((dest/info['name']).stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError):rep.receive(self.packet(payload=rep.MAGIC+b'x'*100)[1],dest)
        self.assertEqual(len(list(dest.iterdir())),1)

    def test_replication_rejects_invalid_and_truncated(self):
        dest=self.root/'backups'
        for stream in (self.packet('../escape')[1], self.packet(payload=b'plaintext'*20)[1],io.BytesIO(self.packet()[1].getvalue()[:-1])):
            with self.assertRaises(ValueError):rep.receive(stream,dest)
        self.assertEqual(list(dest.iterdir()),[])

    def test_replication_rejects_symlink(self):
        dest=self.root/'backups';dest.mkdir();info,stream=self.packet()
        other=self.root/'other';other.write_bytes(b'protected')
        (dest/info['name']).symlink_to(other)
        with self.assertRaises(ValueError):rep.receive(stream,dest)
        self.assertEqual(other.read_bytes(),b'protected')
