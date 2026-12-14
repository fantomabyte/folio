"""Read-only Plaid adapter with explicit Trial opt-in. No money movement endpoints."""
import json, os, threading
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field

PRODUCTION = False

def mode(): return 'production' if PRODUCTION else 'sandbox'
def secret_name(): return 'PLAID_PRODUCTION_SECRET' if PRODUCTION else 'PLAID_SECRET'
LOCK = threading.RLock()
ENDPOINTS = {'/link/token/create','/item/public_token/exchange','/accounts/get','/transactions/sync'}

class PlaidError(Exception):
    def __init__(self, code): self.code = code

def configured(): return bool(os.getenv('PLAID_CLIENT_ID') and os.getenv(secret_name()))

def call(path, **body):
    if path not in ENDPOINTS: raise RuntimeError('Unsupported endpoint')
    if not configured(): raise PlaidError('MISSING_PLAID_CREDENTIALS')
    data = dict(body, client_id=os.environ['PLAID_CLIENT_ID'], secret=os.environ[secret_name()])
    req = Request('https://'+mode()+'.plaid.com'+path, json.dumps(data).encode(), {'Content-Type':'application/json'}, method='POST')
    try:
        with urlopen(req, timeout=30) as res: return json.load(res)
    except HTTPError as e:
        try: code = json.load(e).get('error_code', 'HTTP_ERROR')
        except Exception: code = 'HTTP_ERROR'
        raise PlaidError(code) from None
    except (URLError, TimeoutError, ValueError): raise PlaidError('NETWORK_OR_RESPONSE_ERROR') from None

def cipher(dbpath):
    p = Path(dbpath).parent / ('plaid-'+mode()+'.key')
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError: pass
    else:
        with os.fdopen(fd,'wb') as f: f.write(Fernet.generate_key())
    if p.stat().st_mode & 0o077: raise HTTPException(500,'Plaid key permissions must be 0600')
    return Fernet(p.read_bytes())

def ensure_schema(c):
    c.execute('CREATE TABLE IF NOT EXISTS plaid_items(item_id TEXT PRIMARY KEY, institution TEXT NOT NULL, token BLOB NOT NULL, cursor TEXT, synced_at TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS plaid_accounts(item_id TEXT NOT NULL REFERENCES plaid_items(item_id), provider_id TEXT NOT NULL, local_id INTEGER UNIQUE NOT NULL REFERENCES accounts(id), PRIMARY KEY(item_id,provider_id))')
    c.execute('CREATE TABLE IF NOT EXISTS plaid_removed(tx_id INTEGER PRIMARY KEY REFERENCES transactions(id))')

def cents(value):
    return int((Decimal(str(value))*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))

def account_data(a):
    b=a['balances']; currency=b.get('iso_currency_code')
    if currency!='USD' or a['type'] not in ('depository','credit','loan','investment','brokerage'): return None
    kind={'depository':'cash','credit':'credit','loan':'liability','investment':'investment','brokerage':'investment'}[a['type']]
    v=b.get('current')
    if v is None: return None
    balance=cents(v)*(-1 if kind in ('credit','liability') else 1)
    return kind,balance

def collect(token, original):
    for attempt in range(3):
        cursor=original; changes=[]
        try:
            for _ in range(1000):
                params={'access_token':token,'count':500}
                if cursor is not None: params['cursor']=cursor
                page=call('/transactions/sync', **params)
                changes.append(page); cursor=page['next_cursor']
                if not page['has_more']: return changes,cursor
            raise PlaidError('PAGINATION_LIMIT')
        except PlaidError as e:
            if e.code!='TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION' or attempt==2: raise
    raise AssertionError('unreachable')

def sync(db, dbpath, item_id):
    with LOCK:
        with db() as c: item=c.execute('SELECT * FROM plaid_items WHERE item_id=?',(item_id,)).fetchone()
        if item is None: raise HTTPException(404,'Plaid connection not found')
        try: token=cipher(dbpath).decrypt(item['token']).decode()
        except InvalidToken: raise HTTPException(500,'Cannot decrypt Plaid token; restore the original key') from None
        accounts=call('/accounts/get',access_token=token)['accounts']
        pages,cursor=collect(token,item['cursor'])
        count={'added':0,'modified':0,'removed':0,'skipped':0,'accounts':0}
        prefix='plaid:'+item_id+':'
        with db() as c:
            for a in accounts:
                parsed=account_data(a)
                if parsed is None: count['skipped']+=1; continue
                kind,balance=parsed; provider=a['account_id']; key=prefix+provider
                name=a['name']+(' •'+a['mask'] if a.get('mask') else '')
                c.execute('INSERT INTO accounts(name,institution,kind,balance,external_key) VALUES(?,?,?,?,?) ON CONFLICT(external_key) DO UPDATE SET name=excluded.name,kind=excluded.kind,balance=excluded.balance',(name,item['institution'],kind,balance,key))
                local=c.execute('SELECT id FROM accounts WHERE external_key=?',(key,)).fetchone()[0]
                c.execute('INSERT OR IGNORE INTO plaid_accounts VALUES(?,?,?)',(item_id,provider,local)); count['accounts']+=1
            mappings=dict(c.execute('SELECT provider_id,local_id FROM plaid_accounts WHERE item_id=?',(item_id,)).fetchall())
            for page in pages:
                for t in page['added']+page['modified']:
                    # Do not import pending charges; posted replacements are independent IDs.
                    if t.get('pending') or t.get('iso_currency_code')!='USD' or t['account_id'] not in mappings:
                        count['skipped']+=1; continue
                    key=prefix+t['transaction_id']; old=c.execute('SELECT id FROM transactions WHERE external_key=?',(key,)).fetchone()
                    merchant=t.get('merchant_name') or t.get('name') or 'Unknown merchant'
                    values=(mappings[t['account_id']],date.fromisoformat(t['date']).isoformat(),merchant,-cents(t['amount']),key)
                    c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,external_key) VALUES(?,?,?,?,?) ON CONFLICT(external_key) DO UPDATE SET account_id=excluded.account_id,posted=excluded.posted,merchant=excluded.merchant,amount=excluded.amount',values)
                    local=c.execute('SELECT id FROM transactions WHERE external_key=?',(key,)).fetchone()[0]
                    c.execute('DELETE FROM plaid_removed WHERE tx_id=?',(local,)); count['modified' if old else 'added']+=1
                for t in page['removed']:
                    local=c.execute('SELECT id FROM transactions WHERE external_key=?',(prefix+t['transaction_id'],)).fetchone()
                    if local: count['removed']+=c.execute('INSERT OR IGNORE INTO plaid_removed VALUES(?)',(local[0],)).rowcount
            c.execute('UPDATE plaid_items SET cursor=?,synced_at=CURRENT_TIMESTAMP WHERE item_id=?',(cursor,item_id))
        return count

class Exchange(BaseModel):
    public_token: str=Field(min_length=1,max_length=256)
    institution: str=Field(default='Sandbox institution',max_length=150)

def install(app, db, init, sandbox, dbpath, live=lambda:False):
    def require():
        if not (sandbox() or live()): raise HTTPException(403,'Start a dedicated Plaid workspace')
        if live() and os.getenv('FOLIO_CONFIRM_FREE_TRIAL')!='YES': raise HTTPException(403,'Confirm free Trial plan first')
        if not configured(): raise HTTPException(409,'Set the Plaid credentials for this environment')
        init()
    def safe(fn):
        try: return fn()
        except PlaidError as e: raise HTTPException(502,'Plaid: '+e.code) from None
    @app.get('/api/plaid/status')
    def status():
        if not (sandbox() or live()): return {'sandbox':False,'live':False,'configured':False,'items':[]}
        init()
        with db() as c: return {'sandbox':sandbox(),'live':live(),'configured':configured(),'items':[dict(r) for r in c.execute('SELECT item_id,institution,synced_at FROM plaid_items ORDER BY institution') ]}
    @app.post('/api/plaid/link')
    def link():
        require()
        if live():
            with db() as c:
                if c.execute('SELECT COUNT(*) FROM plaid_items').fetchone()[0]>=10: raise HTTPException(409,'Local connection limit reached')
        r=safe(lambda:call('/link/token/create',client_name='Folio' if live() else 'Folio Sandbox',user={'client_user_id':'folio-local-'+mode()},products=['transactions'],country_codes=['US'],language='en',transactions={'days_requested':90}))
        return {'link_token':r['link_token']}
    @app.post('/api/plaid/exchange')
    def exchange(e:Exchange):
        require()
        if not e.public_token.startswith('public-'+mode()+'-'): raise HTTPException(422,'Wrong Plaid token environment')
        with LOCK:
            if live():
                with db() as c:
                    if c.execute('SELECT COUNT(*) FROM plaid_items').fetchone()[0]>=10: raise HTTPException(409,'Local connection limit reached')
                    if c.execute('SELECT 1 FROM plaid_items WHERE institution=? COLLATE NOCASE',(e.institution,)).fetchone(): raise HTTPException(409,'Institution already linked locally; avoid using another Trial slot')
            box=cipher(dbpath())
            r=safe(lambda:call('/item/public_token/exchange',public_token=e.public_token))
            if not r['access_token'].startswith('access-'+mode()+'-'): raise HTTPException(502,'Unexpected token environment')
            with db() as c: c.execute('INSERT OR IGNORE INTO plaid_items(item_id,institution,token) VALUES(?,?,?)',(r['item_id'],e.institution,box.encrypt(r['access_token'].encode())))
        return {'item_id':r['item_id']}
    @app.post('/api/plaid/sync/{item_id}')
    def sync_item(item_id:str):
        require(); return safe(lambda:sync(db,dbpath(),item_id))
