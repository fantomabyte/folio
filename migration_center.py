"""Local review of migration proposals. No database or Plaid access."""
import argparse
import base64
import fcntl
import json
import os
from pathlib import Path
import secrets
import tempfile
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from migration import PRIVATE, ROOT, digest
from migration_review import triage, validate_decision


def private_path(name, required=True):
    if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
        raise ValueError('Private import directory required')
    if Path(name).name != name or name in ('', '.', '..'):
        raise ValueError('Use private filenames only')
    p = PRIVATE / name
    if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_mode & 0o077)):
        raise ValueError('Private regular files required')
    if required and not p.is_file():
        raise ValueError('Input missing')
    return p


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def atomic_save(path, data):
    fd, temp = tempfile.mkstemp(prefix='.review-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


class ReviewStore:
    def __init__(self, report, review, mapping, output):
        if triage(report) != review:
            raise ValueError('Review queue does not match preview')
        self.groups = {str(g['lines'][0]): g for g in review['groups']}
        self.summary = review['summary']
        self.sources = {s['source_id']: {k: s[k] for k in ('institution','account','mask','target_id')}
                        for s in mapping['sources']}
        self.targets = {t['id']: t['name'] for t in mapping['targets']}
        if any(p['source_id'] not in self.sources or self.sources[p['source_id']]['target_id'] != p['target_id'] for p in report['rows']):
            raise ValueError('Mapping does not agree with preview')
        self.output = output
        self.lock = Lock()
        self.document = {'mode': 'REVIEW_DECISIONS_ONLY', 'preview_digest': digest(report),
                         'review_digest': digest(review), 'mapping_digest': digest(mapping), 'decisions': {}}
        if output.exists():
            saved = read_json(output)
            if not isinstance(saved.get('decisions'), dict) or {k:v for k,v in saved.items() if k != 'decisions'} != {k:v for k,v in self.document.items() if k != 'decisions'}:
                raise ValueError('Decision file belongs to another review')
            for key, decision in saved['decisions'].items():
                self.validate(key, decision)
            self.document = saved

    def validate(self, key, decision):
        if key not in self.groups:
            raise ValueError('Invalid decision group')
        validate_decision(self.groups[key], decision)

    def save(self, key, decision):
        self.validate(key, decision)
        with self.lock:
            updated = dict(self.document, decisions=dict(self.document['decisions'], **{key: decision}))
            atomic_save(self.output, updated)
            self.document = updated

    def clear(self, key):
        if key not in self.groups:
            raise ValueError('Invalid group')
        with self.lock:
            decisions = dict(self.document['decisions'])
            decisions.pop(key, None)
            updated = dict(self.document, decisions=decisions)
            atomic_save(self.output, updated)
            self.document = updated

    def bulk_pairs(self):
        with self.lock:
            decisions = dict(self.document['decisions'])
            n = 0
            for key, group in self.groups.items():
                if group['kind'] == 'strong_alias_pair_proposal' and key not in decisions:
                    decisions[key] = {'action':'approve_pair','note':'Bulk approval of remaining strong pairs'}
                    n += 1
            updated = dict(self.document, decisions=decisions)
            atomic_save(self.output, updated)
            self.document = updated
            return n

    def overview(self):
        decisions = self.document['decisions']
        return {'summary': self.summary, 'groups': len(self.groups), 'recorded': len(decisions),
                'approved_pairs': sum(d['action']=='approve_pair' for d in decisions.values()),
                'deferred': sum(d['action']=='defer' for d in decisions.values()),
                'keep_separate': sum(d['action']=='keep_separate' for d in decisions.values()),
                'manual_resolved': sum(d['action']=='resolve_rows' for d in decisions.values())}

    def listing(self, kind, state, offset):
        decisions = self.document['decisions']
        items = []
        for key,g in self.groups.items():
            if kind != 'all' and g['kind'] != kind:
                continue
            if state == 'unreviewed' and key in decisions or state == 'recorded' and key not in decisions:
                continue
            items.append({'id':key,'kind':g['kind'],'count':len(g['lines']),
                          'date':g['rows'][0]['posted'], 'merchant':g['rows'][0]['merchant'],
                          'account':self.targets.get(g['rows'][0]['target_id'],'Unmapped'),
                          'decision':decisions.get(key)})
        return {'total':len(items),'items':items[offset:offset+25]}

    def detail(self, key):
        g = self.groups[key]
        return dict(g, id=key, decision=self.document['decisions'].get(key),
                    rows=[dict(p, source_account=self.sources[p['source_id']],
                               target_account=self.targets.get(p['target_id'],'Unmapped')) for p in g['rows']])


def create_app(store, password, port):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    host = f'127.0.0.1:{port}'
    expected = 'Basic ' + base64.b64encode(('review:'+password).encode()).decode()

    @app.middleware('http')
    async def private(request: Request, call_next):
        if request.headers.get('host') != host:
            return JSONResponse({'detail':'Local access only'},403)
        if not secrets.compare_digest(request.headers.get('authorization','').encode(), expected.encode()):
            return JSONResponse({'detail':'Login required'},401,headers={'WWW-Authenticate':'Basic realm="Folio migration review"','Cache-Control':'no-store'})
        origin = request.headers.get('origin')
        if origin and origin != 'http://'+host:
            return JSONResponse({'detail':'Cross-origin access rejected'},403)
        if request.method == 'POST' and (origin != 'http://'+host or request.headers.get('content-type','').split(';')[0] != 'application/json'):
            return JSONResponse({'detail':'Same-origin JSON required'},403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        return response

    @app.get('/')
    def home():
        return FileResponse(ROOT/'migration_ui'/'index.html')

    app.mount('/assets', StaticFiles(directory=ROOT/'migration_ui'),name='assets')

    @app.get('/api/overview')
    def overview():
        return store.overview()

    @app.get('/api/groups')
    def groups(kind: str='all', state: str='unreviewed', offset: int=0):
        if kind not in ('all','manual_review','strong_alias_pair_proposal') or state not in ('all','unreviewed','recorded') or offset < 0:
            raise HTTPException(400,'Invalid filter')
        return store.listing(kind,state,offset)

    @app.get('/api/groups/{key}')
    def detail(key: str):
        if key not in store.groups:
            raise HTTPException(404,'Group not found')
        return store.detail(key)

    @app.post('/api/groups/{key}')
    def save(key: str, decision: dict):
        try:
            if decision == {'action':'clear'}:
                store.clear(key)
            else:
                store.save(key,decision)
        except ValueError as e:
            raise HTTPException(400,str(e)) from None
        except OSError:
            raise HTTPException(500,'Could not save private decisions') from None
        return store.overview()

    @app.post('/api/approve-remaining-pairs')
    def bulk(body: dict):
        if body != {'confirmation':'APPROVE REMAINING STRONG PAIRS'}:
            raise HTTPException(400,'Explicit confirmation required')
        try:
            return {'approved':store.bulk_pairs()}
        except OSError:
            raise HTTPException(500,'Could not save private decisions') from None

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('mapping','report','review','decisions'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--port',type=int,default=8770)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if len({args.mapping,args.report,args.review,args.decisions}) != 4:
            raise ValueError('Input and output names must differ')
        if not 1024 <= args.port <= 65535:
            raise ValueError('Invalid port')
        # Only one review server may edit decisions in the import directory.
        lockpath = private_path('.migration-center.lock',False)
        with lockpath.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            store = ReviewStore(read_json(private_path(args.report)),read_json(private_path(args.review)),
                                read_json(private_path(args.mapping)),private_path(args.decisions,False))
            password = secrets.token_urlsafe(24)
            print(f'Open http://127.0.0.1:{args.port}/\nUsername: review\nTemporary password: {password}\nOnly review decisions are saved. No financial database access.',flush=True)
            uvicorn.run(create_app(store,password,args.port),host='127.0.0.1',port=args.port,access_log=False)
    except (ValueError,OSError,KeyError,TypeError):
        raise SystemExit('Migration Center could not start. Check private input files, decision file, and other running review servers.') from None


if __name__ == '__main__':
    main()
