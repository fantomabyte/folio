"""Apple Web Push. Only fixed test/alert markers leave this workspace."""
import base64
import http.client
import json
import logging
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException
from pydantic import BaseModel, Field
import alerts

HOST = 'web.push.apple.com'
ORIGIN = 'https://' + HOST
CURVE = ec.SECP256R1()


class Device(BaseModel):
    endpoint: str = Field(pattern=r'^https://web\.push\.apple\.com/[a-zA-Z0-9_./=-]+$',max_length=2048)


class Subscription(Device):
    email: str = Field(pattern=r'^[a-zA-Z0-9._+-]+@[A-Za-z0-9.-]+\.[a-zA-Z]+$',max_length=254)
    auth: str = Field(max_length=32)
    key: str = Field(max_length=100)


def ensure(c):
    c.execute('CREATE TABLE IF NOT EXISTS push_identity(id INTEGER PRIMARY KEY,secret BLOB)')
    c.execute('''CREATE TABLE IF NOT EXISTS push_device(
        endpoint TEXT PRIMARY KEY, config TEXT, seen TEXT, tested INTEGER DEFAULT 0,
        failed INTEGER DEFAULT 0)''')


def encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def decode(value):
    return base64.b64decode(value+'='*(-len(value)%4),altchars=b'-_',validate=True)


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)


def identity(c):
    row=c.execute('SELECT secret FROM push_identity WHERE id=1').fetchone()
    if not row:
        key=ec.generate_private_key(CURVE)
        c.execute('INSERT OR IGNORE INTO push_identity VALUES(1,?)',
                  (key.private_numbers().private_value.to_bytes(32,'big'),))
        return identity(c)
    return ec.derive_private_key(int.from_bytes(row[0],'big'),CURVE)


def encrypt(receiver,auth,message,sender,salt):
    # RFC 8291, one short final aes128gcm record
    point=ec.EllipticCurvePublicKey.from_encoded_point(CURVE,receiver)
    shared=sender.exchange(ec.ECDH(),point)
    pub=public(sender)
    info=b'WebPush: info\0'+receiver+pub
    ikm=HKDF(hashes.SHA256(),32,auth,info).derive(shared)
    key=HKDF(hashes.SHA256(),16,salt,b'Content-Encoding: aes128gcm\0').derive(ikm)
    nonce=HKDF(hashes.SHA256(),12,salt,b'Content-Encoding: nonce\0').derive(ikm)
    return salt+(4096).to_bytes(4,'big')+bytes([len(pub)])+pub+AESGCM(key).encrypt(nonce,message+b'\x02',None)


def deliver(device,key,test=False):
    claims=dict(aud=ORIGIN,exp=int(time.time())+3600,sub='mailto:'+device.email)
    jwt=encode(b'{"typ":"JWT","alg":"ES256"}')+'.'+encode(json.dumps(claims).encode())
    sig=utils.decode_dss_signature(key.sign(jwt.encode(),ec.ECDSA(hashes.SHA256())))
    token=jwt+'.'+encode(b''.join(n.to_bytes(32,'big') for n in sig))
    body=encrypt(decode(device.key),decode(device.auth),b'test' if test else b'alert',
                 ec.generate_private_key(CURVE),secrets.token_bytes(16))
    headers={'Authorization':'vapid t='+token+', k='+encode(public(key)),
             'Content-Encoding':'aes128gcm','TTL':'300','Content-Type':'application/octet-stream'}
    conn=http.client.HTTPSConnection(HOST,timeout=10)
    try:
        conn.request('POST',device.endpoint[len(ORIGIN):],body,headers)
        return conn.getresponse().status
    except (OSError,http.client.HTTPException):
        return 503
    finally:
        conn.close()


def current(c):
    day=datetime.now(ZoneInfo('America/Chicago')).date()
    return sorted({a['key'] for a in alerts.build(c,day)['items'] if a['status']=='new'})


def send(db,row,key,seen=None):
    code=deliver(Subscription.model_validate_json(row['config']),key,seen is None)
    ok=200<=code<300
    with db() as c:
        args=(row['endpoint'],row['config'])
        if code in (404,410):
            c.execute('DELETE FROM push_device WHERE endpoint=? AND config=?',args)
        else:
            c.execute('UPDATE push_device SET failed=?,seen=coalesce(?,seen) WHERE endpoint=? AND config=?',
                      (int(not ok),json.dumps(seen) if ok and seen is not None else None,*args))
    return ok


def check(db):
    with db() as c:
        devices=list(c.execute('SELECT * FROM push_device'))
        if not devices:
            return
        key=identity(c)
        keys=current(c)
    for row in devices:
        if set(keys)-set(json.loads(row['seen'])):
            send(db,row,key,keys)


def run(stop,db):
    while not stop.wait(300):
        try:
            check(db)
        except Exception:
            logging.warning('Folio push check failed. Retrying next interval.')


def install(app,db,enabled):
    def require():
        if not enabled():
            raise HTTPException(403,'Requires a live HTTPS workspace')

    @app.get('/api/push')
    def config():
        require()
        with db() as c:
            return dict(key=encode(public(identity(c))))

    @app.post('/api/push')
    def subscribe(d:Subscription):
        require()
        try:
            if len(decode(d.auth))!=16 or len(decode(d.key))!=65:
                raise ValueError
            ec.EllipticCurvePublicKey.from_encoded_point(CURVE,decode(d.key))
        except ValueError:
            raise HTTPException(422,'Invalid subscription')
        with db() as c:
            c.execute('INSERT OR REPLACE INTO push_device(endpoint,config,seen) VALUES(?,?,?)',
                      (d.endpoint,d.model_dump_json(),json.dumps(current(c))))
        return dict(ok=True)

    @app.post('/api/push/status')
    def status(d:Device):
        require()
        with db() as c:
            row=c.execute('SELECT failed FROM push_device WHERE endpoint=?',(d.endpoint,)).fetchone()
            return dict(active=bool(row),failed=bool(row and row[0]))

    @app.delete('/api/push')
    def disable(d:Device):
        require()
        with db() as c:
            c.execute('DELETE FROM push_device WHERE endpoint=?',(d.endpoint,))
        return dict(ok=True)

    @app.post('/api/push/test')
    def test(d:Device):
        require()
        with db() as c:
            row=c.execute('SELECT * FROM push_device WHERE endpoint=?',(d.endpoint,)).fetchone()
            if not row:
                raise HTTPException(404,'Enable notifications again.')
            now=int(time.time())
            if not c.execute('UPDATE push_device SET tested=? WHERE endpoint=? AND tested<=?',
                             (now,d.endpoint,now-30)).rowcount:
                raise HTTPException(429,'Wait 30 seconds before testing again.')
            key=identity(c)
        if not send(db,row,key):
            raise HTTPException(502,'Delivery failed. Check the Pi connection and try again.')
        return dict(ok=True)
