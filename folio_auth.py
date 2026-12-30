"""Single-user Tailscale HTTPS sessions. Uvicorn runs a single worker."""
import json
import os
import secrets
import time
from collections import deque
from urllib.parse import urlsplit

import webauthn
from fastapi.responses import FileResponse, JSONResponse
from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria,
    ResidentKeyRequirement, UserVerificationRequirement, PublicKeyCredentialDescriptor)

IDLE = 300
MAX_AGE = 43200
COOKIE = '__Host-folio'
TICKET = '__Host-folio-challenge'
sessions = {}
challenges = {}
failed = deque()
public = {'/folio-worker.js','/apple-touch-icon.png','/apple-touch-icon-precomposed.png',
          '/static/folio-icon-180.png','/static/folio-icon-192.png','/static/folio-icon-512.png',
          '/static/unlock.js','/static/unlock.css','/static/folio.svg',
          '/static/folio-touch.png','/static/folio.webmanifest'}
pages = {'/','/Overview/','/Transactions/','/Accounts/','/Bills/','/Budgets/',
         '/Recurring/','/Insights/','/Reports/','/Rules/','/Planning/','/Payments/','/Settings/'}


def ensure(c):
    c.execute('''CREATE TABLE IF NOT EXISTS folio_passkeys(
        credential BLOB PRIMARY KEY, public_key BLOB NOT NULL, counter INTEGER NOT NULL,
        origin TEXT NOT NULL)''')


def error(message='Unlock required', status=401):
    return JSONResponse({'detail':message},status)


def set_cookie(response,name,value,seconds):
    response.set_cookie(name,value,max_age=seconds,path='/',secure=True,httponly=True,samesite='strict')
    return response


def issue(previous, now, origin):
    sessions.pop(previous,None)
    if len(sessions)>=64:
        sessions.pop(next(iter(sessions)))
    key=secrets.token_urlsafe(32)
    sessions[key]=(now,now,origin)
    return set_cookie(JSONResponse({'ok':True}),COOKIE,key,MAX_AGE)


def begin(enroll, origin, now, db):
    rp=urlsplit(origin).hostname
    with db() as c:
        ensure(c)
        credentials=[PublicKeyCredentialDescriptor(id=r[0]) for r in
                     c.execute('SELECT credential FROM folio_passkeys WHERE origin=?',(origin,))]
    if enroll:
        opts=webauthn.generate_registration_options(rp_id=rp,rp_name='Folio',user_name='folio',
            user_id=b'folio',exclude_credentials=credentials,authenticator_selection=AuthenticatorSelectionCriteria(
                authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED))
    else:
        if not credentials:return error('Use Password & passkey setup to create your first passkey.',400)
        opts=webauthn.generate_authentication_options(rp_id=rp,allow_credentials=credentials,
            user_verification=UserVerificationRequirement.REQUIRED)
    ticket=secrets.token_urlsafe(32)
    if len(challenges)>=128:
        challenges.pop(next(iter(challenges)))
    challenges[ticket]=(now,origin,enroll,opts.challenge)
    return set_cookie(JSONResponse(json.loads(webauthn.options_to_json(opts))),TICKET,ticket,120)


def verify(c, data, origin, enroll, challenge):
    args=dict(credential=data,expected_challenge=challenge,expected_origin=origin,
              expected_rp_id=urlsplit(origin).hostname,require_user_verification=True)
    if enroll:
        result=webauthn.verify_registration_response(**args)
        c.execute('INSERT INTO folio_passkeys VALUES(?,?,?,?)',
                  (result.credential_id,result.credential_public_key,result.sign_count,origin))
    else:
        cred=webauthn.base64url_to_bytes(data['rawId'])
        row=c.execute('SELECT public_key,counter FROM folio_passkeys WHERE credential=? AND origin=?',
                      (cred,origin)).fetchone()
        if not row:
            raise ValueError('Unknown credential')
        result=webauthn.verify_authentication_response(**args,credential_public_key=row[0],
            credential_current_sign_count=row[1])
        if result.credential_id!=cred:
            raise ValueError('Credential mismatch')
        c.execute('UPDATE folio_passkeys SET counter=? WHERE credential=?',(result.new_sign_count,cred))


async def gate(request, origin, db, root):
    path=request.url.path
    now=time.monotonic()
    for key,(created,last,site) in list(sessions.items()):
        if now-last>=IDLE or now-created>=MAX_AGE:
            sessions.pop(key,None)
    for key,entry in list(challenges.items()):
        if now-entry[0]>=120:
            challenges.pop(key,None)
    token=request.cookies.get(COOKIE)
    session=sessions.get(token)
    valid=session and session[2]==origin
    if request.method=='GET' and path in public:
        return None
    if request.method=='GET' and (path=='/unlock' or (not valid and path in pages)):
        return FileResponse(root/'unlock.html')
    if not path.startswith('/auth/'):
        return None if valid else error()
    if request.method!='POST':
        return error('POST required',405)
    if path=='/auth/lock':
        sessions.pop(token,None)
        return set_cookie(JSONResponse({'ok':True}),COOKIE,'',0)
    if path in ('/auth/check','/auth/activity'):
        if not valid:return error()
        if path=='/auth/activity':
            sessions[token]=(session[0],now,origin)
        return JSONResponse({'seconds':max(0,int(min(session[0]+MAX_AGE,sessions[token][1]+IDLE)-now))})
    if path=='/auth/options':
        return begin(False,origin,now,db)
    try:
        raw=await request.body()
        if len(raw)>65536:return error('Request too large',413)
        data=json.loads(raw)
        if not isinstance(data,dict):raise ValueError()
    except (ValueError,UnicodeError):
        return error('Invalid request',400)
    now=time.monotonic()
    if path in ('/auth/password','/auth/enroll','/auth/revoke'):
        while failed and now-failed[0]>=60:failed.popleft()
        if len(failed)>=5:return error('Wait one minute before trying again.',429)
        password=data.get('password')
        expected=os.environ.get('FOLIO_LOCAL_PASSWORD','')
        if not isinstance(password,str) or len(expected)<16 or not secrets.compare_digest(
                password.encode('utf-8','surrogatepass'),expected.encode()):
            failed.append(now)
            return error('Incorrect Folio password.')
        if path=='/auth/enroll':
            return begin(True,origin,now,db)
        if path=='/auth/revoke':
            with db() as c:
                ensure(c)
                c.execute('DELETE FROM folio_passkeys')
            sessions.clear()
            challenges.clear()
        return issue(token,now,origin)
    if path=='/auth/finish':
        pending=challenges.pop(request.cookies.get(TICKET),None)
        if not pending or pending[1]!=origin or now-pending[0]>=120:
            return error('Request expired. Try again.')
        try:
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                ensure(c)
                verify(c,data,origin,pending[2],pending[3])
        except Exception:
            return error('Passkey verification failed. Try again or use your Folio password.')
        return issue(token,now,origin)
    return error('Unknown action',404)
