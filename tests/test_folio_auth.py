"""Synthetic single-user passkey and session tests. No bank or real credentials."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch
import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
import app
import folio_auth as auth

HOST='pi-node1.example.ts.net'
ORIGIN='https://'+HOST+':8444'
PASSWORD='synthetic-test-password'

def enc(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()

class AccessTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.multiple(app,LIVE=True,DB=Path(tmp.name)/'test.db'),
                  patch.dict(os.environ,FOLIO_HTTPS_ORIGIN=ORIGIN,FOLIO_LOCAL_PASSWORD=PASSWORD)):
            p.start()
            self.addCleanup(p.stop)
        auth.sessions.clear()
        auth.challenges.clear()
        auth.failed.clear()
        for store in (auth.sessions,auth.challenges,auth.failed):self.addCleanup(store.clear)
        self.client=TestClient(app.app,base_url=ORIGIN,client=('127.0.0.1',50000),
            headers={'x-forwarded-host':HOST+':8444','x-forwarded-proto':'https'})
        self.key=ec.generate_private_key(ec.SECP256R1())
        self.id=secrets.token_bytes(32)

    def post(self,path,data=None):
        return self.client.post('/auth/'+path,json=data or {},headers={'origin':ORIGIN})

    def credential(self,enroll=False,verified=True):
        options=self.post('enroll' if enroll else 'options',{'password':PASSWORD}).json()
        client=json.dumps({'type':'webauthn.create' if enroll else 'webauthn.get',
                           'challenge':options['challenge'],'origin':ORIGIN}).encode()
        flags=1|(4 if verified else 0)|(64 if enroll else 0)
        data=hashlib.sha256(HOST.encode()).digest()+bytes([flags])+bytes(4)
        response={'clientDataJSON':enc(client)}
        if enroll:
            pub=self.key.public_key().public_numbers()
            cose=cbor2.dumps({1:2,3:-7,-1:1,-2:pub.x.to_bytes(32,'big'),-3:pub.y.to_bytes(32,'big')})
            data+=bytes(16)+len(self.id).to_bytes(2,'big')+self.id+cose
            response['attestationObject']=enc(cbor2.dumps({'fmt':'none','attStmt':{},'authData':data}))
        else:
            sig=self.key.sign(data+hashlib.sha256(client).digest(),ec.ECDSA(hashes.SHA256()))
            response.update(signature=enc(sig),authenticatorData=enc(data),userHandle=enc(b'folio'))
        return dict(id=enc(self.id),rawId=enc(self.id),type='public-key',response=response)

    def test_device_unlock_and_revoke(self):
        self.assertEqual(self.post('enroll',{'password':'wrong'}).status_code,401)
        self.post('finish',self.credential(True)).raise_for_status()
        self.post('lock').raise_for_status()
        self.assertEqual(self.client.get('/api/state').status_code,401)
        self.assertEqual(self.post('finish',self.credential(verified=False)).status_code,401)
        self.post('finish',self.credential()).raise_for_status()
        self.post('check').raise_for_status()
        self.post('revoke',{'password':PASSWORD}).raise_for_status()
        self.post('lock').raise_for_status()
        self.assertEqual(self.post('options').status_code,400)

    def test_expiry_and_activity(self):
        self.assertIn('Unlock Folio',self.client.get('/Overview/').text)
        with patch.object(auth,'time') as clock:
            clock.monotonic.return_value=100
            login=self.post('password',{'password':PASSWORD})
            self.assertIn('HttpOnly',login.headers['set-cookie'])
            self.assertIn('Secure',login.headers['set-cookie'])
            self.assertIn('SameSite=strict',login.headers['set-cookie'])
            clock.monotonic.return_value=310
            self.post('activity').raise_for_status()
            clock.monotonic.return_value=600
            self.post('check').raise_for_status()
            self.assertIn('no-store',self.client.get('/api/workspace').headers['cache-control'])
            clock.monotonic.return_value=610
            self.assertEqual(self.post('check').status_code,401)
            self.assertEqual(self.client.get('/api/export').status_code,401)
            self.assertEqual(self.client.get('/static/app.js').status_code,401)

    def test_recovery_and_origin(self):
        self.assertEqual(self.client.post('/auth/password',json={'password':PASSWORD}).status_code,403)
        self.assertEqual(self.client.get('/static/unlock.js').status_code,200)
        for _ in range(5):
            self.assertEqual(self.post('password',{'password':'wrong'}).status_code,401)
        self.assertEqual(self.post('password',{'password':'wrong'}).status_code,429)

    def test_static_cache_is_scoped(self):
        self.post('password',{'password':PASSWORD}).raise_for_status()
        code=self.client.get('/static/app.js?v='+app.app.version,headers={'accept-encoding':'gzip'})
        self.assertEqual(code.headers['content-encoding'],'gzip')
        self.assertEqual(code.headers['cache-control'],'private, max-age=86400')
        for path in ['/Overview/','/api/workspace','/api/export','/static/index.html']:
            self.assertEqual(self.client.get(path).headers['cache-control'],'no-store')

    def test_push_requires_unlock(self):
        app.init()
        worker=self.client.get('/folio-worker.js')
        self.assertEqual(worker.status_code,200)
        self.assertIn('javascript',worker.headers['content-type'])
        self.assertEqual(self.client.get('/api/push').status_code,401)
        self.assertIn('unlock.js',self.client.get('/Overview/?inbox=1').text)
        self.post('password',{'password':PASSWORD}).raise_for_status()
        self.assertIn('key',self.client.get('/api/push').json())
        self.assertIn('notifications.js',self.client.get('/Overview/?inbox=1').text)
