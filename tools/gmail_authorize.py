#!/usr/bin/env python3
"""One-time desktop OAuth authorization; no credentials are printed or sent to Folio's HTTP UI."""
import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gmail_orders import GmailError, SCOPE, TOKEN_URL, request_json, check_scope, validate_credential, GmailClient
AUTH_URL='https://accounts.google.com/o/oauth2/v2/auth'


def authorize(client_file):
    try:
        source=json.loads(client_file.read_text())['installed']
        client_id=source['client_id'];client_secret=source['client_secret']
        if not isinstance(client_id,str) or not isinstance(client_secret,str) or not client_id or not client_secret:raise ValueError
    except (OSError,ValueError,KeyError,TypeError):
        raise GmailError('Select the downloaded Desktop app client JSON.') from None
    state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    result={}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            u=urlsplit(self.path);q=parse_qs(u.query)
            if u.path!='/oauth2/callback' or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}' or not secrets.compare_digest(q.get('state',[''])[0],state):
                self.send_error(400,'Invalid callback');return
            result.update(code=q.get('code',[''])[0],error=bool(q.get('error')))
            body=b'Authorization response received. Close this tab and return to the terminal.'
            self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    with HTTPServer(('127.0.0.1',0),Handler) as server:
        server.timeout=1
        redirect=f'http://127.0.0.1:{server.server_port}/oauth2/callback'
        url=AUTH_URL+'?'+urlencode(dict(client_id=client_id,redirect_uri=redirect,response_type='code',scope=SCOPE,access_type='offline',prompt='consent',state=state,code_challenge=challenge,code_challenge_method='S256'))
        print('Opening Google authorization in your browser. Select the Gmail account that receives Amazon orders.')
        if not webbrowser.open(url):print('Open this authorization URL locally in your browser:\n'+url)
        deadline=time.monotonic()+300
        while not result and time.monotonic()<deadline:server.handle_request()
    if not result.get('code') or result.get('error'):raise GmailError('Authorization canceled or expired. Run the command again.')
    token=request_json(TOKEN_URL,form=dict(client_id=client_id,client_secret=client_secret,code=result['code'],redirect_uri=redirect,code_verifier=verifier,grant_type='authorization_code'))
    check_scope(token)
    credential=validate_credential(dict(client_id=client_id,client_secret=client_secret,refresh_token=token.get('refresh_token'),scope=SCOPE))
    # Confirm the authorized account contains the expected label. Never read message contents here.
    GmailClient(credential)
    return credential


def main():
    parser=argparse.ArgumentParser();parser.add_argument('client_json',type=Path);parser.add_argument('--output',type=Path,default=Path.home()/'.config/folio/gmail-oauth.json');args=parser.parse_args()
    os.umask(0o077)
    if args.output.exists() or args.output.is_symlink():raise GmailError('Credential output already exists; move it to a private location before reauthorizing.')
    args.output.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    credential=authorize(args.client_json)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as f:json.dump(credential,f)
    print('Gmail read-only authorization and Folio-Amazon label verified. Private credential saved locally.')

if __name__=='__main__':
    try:main()
    except GmailError as exc:raise SystemExit(str(exc)) from None
