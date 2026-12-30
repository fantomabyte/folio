import unittest
from unittest.mock import patch
import sqlite3
from contextlib import contextmanager
from fastapi import FastAPI
from fastapi.testclient import TestClient
import push as p


class PushTests(unittest.TestCase):
    def test_rfc8291(self):
        # RFC 8291 section 5 example
        expected='DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN'
        sender=p.ec.derive_private_key(int.from_bytes(p.decode('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'),'big'),p.CURVE)
        receiver=p.decode('BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4')
        body=p.encrypt(receiver,p.decode('BTBZMqHH6r4Tts7J_aSIgg'),b'When I grow up, I want to be a watermelon',sender,p.decode(expected)[:16])
        self.assertEqual(p.encode(body),expected)

    def test_device(self):
        c=sqlite3.connect(':memory:',check_same_thread=False)
        self.addCleanup(c.close)
        c.row_factory=sqlite3.Row
        p.ensure(c)
        @contextmanager
        def db():
            with c:
                yield c
        app=FastAPI()
        enabled=False
        p.install(app,db,lambda:enabled)
        client=TestClient(app)
        url='/api/push'
        self.assertEqual(client.get(url).status_code,403)
        enabled=True
        key=client.get(url).json()['key']
        self.assertEqual(client.get(url).json()['key'],key)
        info=dict(endpoint=p.ORIGIN+'/abc')
        sub=dict(**info,key=key,auth=p.encode(bytes(16)),email='a@example.org')
        self.assertEqual(client.post(url,json={**sub,'endpoint':'https://example.org/x'}).status_code,422)
        with patch.object(p,'current',return_value=['one']) as keys,patch.object(p,'deliver',return_value=201) as send:
            client.post(url,json=sub).raise_for_status()
            p.check(db)
            send.assert_not_called()
            keys.return_value=['one','two']
            p.check(db)
            p.check(db)
            self.assertEqual(send.call_count,1)
            client.post(url+'/test',json=info).raise_for_status()
            self.assertEqual(client.post(url+'/test',json=info).status_code,429)
            keys.return_value=['three']
            send.return_value=410
            p.check(db)
            self.assertFalse(client.post(url+'/status',json=info).json()['active'])
            client.post(url,json=sub).raise_for_status()
            client.request('DELETE',url,json=info).raise_for_status()
            self.assertFalse(client.post(url+'/status',json=info).json()['active'])

    def test_transport(self):
        key=p.ec.generate_private_key(p.CURVE)
        device=p.Subscription(endpoint=p.ORIGIN+'/example',key=p.encode(p.public(key)),
                              auth=p.encode(bytes(16)),email='admin@example.org')
        with patch.object(p.http.client,'HTTPSConnection') as client:
            client.return_value.getresponse.return_value.status=201
            self.assertEqual(p.deliver(device,key),201)
            client.assert_called_once_with(p.HOST,timeout=10)
            method,path,body,headers=client.return_value.request.call_args.args
            self.assertEqual((method,path),('POST','/example'))
            self.assertEqual(headers['Content-Encoding'],'aes128gcm')
            jwt=headers['Authorization'].split('t=',1)[1].split(',')[0]
            msg,sig=jwt.rsplit('.',1)
            raw=p.decode(sig)
            der=p.utils.encode_dss_signature(int.from_bytes(raw[:32],'big'),int.from_bytes(raw[32:],'big'))
            key.public_key().verify(der,msg.encode(),p.ec.ECDSA(p.hashes.SHA256()))
            self.assertEqual(p.json.loads(p.decode(msg.split('.')[1]))['aud'],p.ORIGIN)
