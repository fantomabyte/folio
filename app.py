"""Folio: local-only finance workspace. Amounts stored as integer cents."""
import csv, io, os, sqlite3, hashlib, json, uuid, base64, secrets
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal
from contextlib import contextmanager
from deployment_security import request_origin, configured_origin
import splits
import folio_auth
import push
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get('FOLIO_DB', ROOT / 'data' / 'folio.sqlite3'))
DEMO = os.environ.get('FOLIO_DEMO') == '1'
SANDBOX = os.environ.get('FOLIO_SANDBOX') == '1'
LIVE = os.environ.get('FOLIO_LIVE') == '1'
if LIVE:
    if SANDBOX or DEMO or 'FOLIO_DB' in os.environ: raise RuntimeError('Live mode requires a separate workspace')
    if os.getenv('FOLIO_CONFIRM_FREE_TRIAL')!='YES': raise RuntimeError('Confirm your Plaid Dashboard shows the free Trial plan before proceeding')
    if not os.getenv('PLAID_CLIENT_ID') or not os.getenv('PLAID_PRODUCTION_SECRET'): raise RuntimeError('Production credentials required')
    if len(os.getenv('FOLIO_LOCAL_PASSWORD',''))<16: raise RuntimeError('Set a unique local password of at least 16 characters')
    DB = ROOT / 'data' / 'plaid-live.sqlite3'
    import plaid_sync
    plaid_sync.PRODUCTION = True
if SANDBOX:
    if DEMO or 'FOLIO_DB' in os.environ: raise RuntimeError('Sandbox requires its own database; unset FOLIO_DEMO and FOLIO_DB')
    DB = ROOT / 'data' / 'plaid-sandbox.sqlite3'
os.umask(0o077)
if DEMO and 'FOLIO_DB' not in os.environ: DB = ROOT / 'data' / 'demo.sqlite3'
app = FastAPI(title='Folio', version='0.7.0-beta.27', docs_url=None, redoc_url=None, openapi_url=None)

@contextmanager
def db():
    DB.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL, institution TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL CHECK(kind IN ('cash','credit','investment','asset','liability')), balance INTEGER NOT NULL DEFAULT 0, external_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS transactions(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), posted TEXT NOT NULL, merchant TEXT NOT NULL, amount INTEGER NOT NULL, category TEXT NOT NULL DEFAULT 'Uncategorized', note TEXT NOT NULL DEFAULT '', ignored TEXT NOT NULL DEFAULT '' CHECK(ignored IN ('','budget','everything')), tags TEXT NOT NULL DEFAULT '', external_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS tx_review(tx_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE, receipt TEXT NOT NULL, reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS tx_review_changed AFTER UPDATE OF merchant,posted,amount,account_id ON transactions
WHEN OLD.merchant<>NEW.merchant OR OLD.posted<>NEW.posted OR OLD.amount<>NEW.amount OR OLD.account_id<>NEW.account_id
BEGIN DELETE FROM tx_review WHERE tx_id=NEW.id; END;
CREATE INDEX IF NOT EXISTS transactions_posted_idx ON transactions(posted DESC,id DESC);
CREATE INDEX IF NOT EXISTS transactions_category_posted_idx ON transactions(category,posted DESC,id DESC);
CREATE TABLE IF NOT EXISTS bills(id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>=0), due TEXT NOT NULL, cadence TEXT NOT NULL DEFAULT 'monthly', paid INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, tx_id INTEGER NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
'''

def init():
    with db() as c:
        c.executescript(SCHEMA)
        from plaid_sync import ensure_schema
        ensure_schema(c)
        from finance import ensure_schema as ensure_finance_schema
        ensure_finance_schema(c)
        import alerts
        alerts.ensure(c)
        import insights
        insights.ensure(c)
        push.ensure(c)
        from operations_health import ensure as ensure_health
        ensure_health(c)
        from planning import ensure as ensure_planning
        ensure_planning(c)
        from bill_intelligence import ensure as ensure_bills
        ensure_bills(c)
        if DEMO and not c.execute("SELECT 1 FROM meta WHERE key='demo_seeded'").fetchone():
            if c.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]: raise RuntimeError('Refusing to seed a nonempty database')
            c.executemany('INSERT INTO accounts(name,institution,kind,balance) VALUES(?,?,?,?)', [('Everyday checking','Demo Bank','cash',385000),('Emergency savings','Demo Bank','cash',500000),('Rewards card','Demo Credit','credit',-146000),('Investment account','Demo Brokerage','investment',2465000),('Vehicle','Manual','asset',1800000),('Auto loan','Manual','liability',-640000)])
            now=date.today(); first=now.replace(day=1)
            samples=[(1,0,'Payroll',356012,'Income','', '', ''),(3,1,'Market Basket',-12430,'Groceries','','','household'),(3,2,'Coffee House',-1825,'Dining & Drinks','','',''),(3,3,'Online Store',-4599,'Shopping','Replacement charger','budget','personal'),(3,4,'Fuel Station',-4215,'Auto & Transport','','',''),(1,5,'Electric Utility',-11820,'Bills & Utilities','','',''),(3,6,'Streaming Service',-1599,'Entertainment','','',''),(3,7,'Online Store',-2499,'Uncategorized','','',''),(1,8,'Mortgage',-165000,'Housing','','',''),(3,9,'Market Basket',-8650,'Groceries','','','')]
            c.executemany('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags) VALUES(?,?,?,?,?,?,?,?)',[(a,max(first,now-timedelta(days=d)).isoformat(),m,v,k,n,i,t) for a,d,m,v,k,n,i,t in samples])
            c.executemany('INSERT INTO bills(name,amount,due,cadence) VALUES(?,?,?,?)',[('Internet',6500,(now+timedelta(days=3)).isoformat(),'monthly'),('Water',9200,(now+timedelta(days=7)).isoformat(),'monthly'),('Insurance',13500,(now+timedelta(days=11)).isoformat(),'monthly')])
            c.execute("INSERT INTO meta VALUES('demo_seeded','1')")

@app.middleware('http')
async def local_only(request: Request, call_next):
    # Host and origin checks protect the loopback-only development server from browser cross-origin writes.
    expected_origin = request_origin(request, LIVE, os.getenv('FOLIO_HTTPS_ORIGIN', ''))
    if expected_origin is None:
        return JSONResponse({'detail':'Private access only'},403)
    secure_site=LIVE and expected_origin.startswith('https://')
    if LIVE and not secure_site:
        try:
            auth=request.headers.get('authorization','')
            scheme,encoded=auth.split(' ',1)
            user,password=base64.b64decode(encoded,validate=True).decode('utf-8').split(':',1)
            valid=scheme.lower()=='basic' and user=='folio' and secrets.compare_digest(password.encode(),os.environ['FOLIO_LOCAL_PASSWORD'].encode())
        except (ValueError,UnicodeError,KeyError): valid=False
        if not valid: return JSONResponse({'detail':'Local login required'},401,headers={'WWW-Authenticate':'Basic realm="Folio local", charset="UTF-8"','Cache-Control':'no-store'})
    origin=request.headers.get('origin')
    if (origin and origin != expected_origin) or (expected_origin.startswith('https://') and request.method in ('POST','PATCH','DELETE','PUT') and origin != expected_origin):
        return JSONResponse({'detail':'Cross-origin access rejected'},403)
    if request.method in ('POST','PATCH','DELETE') and not request.headers.get('content-type','').startswith('application/json'):
        return JSONResponse({'detail':'JSON required'},415)
    response=await folio_auth.gate(request,expected_origin,db,ROOT) if secure_site else None
    if response is None:
        response=await call_next(request)
    # Only release-versioned application code is cacheable. No API data or HTML.
    asset=(request.method=='GET' and response.status_code==200 and
           request.url.path.startswith('/static/') and request.url.path.count('/')==2 and
           request.url.path.endswith(('.js','.css')) and request.query_params.get('v')==app.version)
    response.headers['Cache-Control']='private, max-age=86400' if asset else 'no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    if expected_origin.startswith('https://'):
        response.headers['Strict-Transport-Security']='max-age=31536000'
    response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
    if SANDBOX or LIVE:
        response.headers['Content-Security-Policy'] += '; frame-src https://cdn.plaid.com; connect-src \'self\' https://sandbox.plaid.com https://production.plaid.com'
        response.headers['Content-Security-Policy'] = response.headers['Content-Security-Policy'].replace("script-src 'self'","script-src 'self' https://cdn.plaid.com/link/v2/stable/link-initialize.js")
    return response

class Account(BaseModel):
    name: str=Field(min_length=1,max_length=100)
    institution: str=''
    kind: str='cash'
    balance: int=0
class Tx(BaseModel):
    account_id: int
    posted: date
    merchant: str=Field(min_length=1,max_length=300)
    amount: int
    category: str='Uncategorized'
    note: str=''
    ignored: str=''
    tags: str=''
class Edit(BaseModel):
    reporting_date: date|None=None
    category: str
    note: str=''
    ignored: str=''
    tags: str=''
class Bill(BaseModel):
    name: str=Field(min_length=1,max_length=200)
    amount: int=Field(ge=0)
    due: date
    cadence: str='monthly'
    paid: bool=False
class Import(BaseModel):
    text: str=Field(max_length=12000000)
    confirm: bool=False

@app.get('/')
@app.get('/Overview/')
@app.get('/Transactions/')
@app.get('/Accounts/')
@app.get('/Bills/')
@app.get('/Budgets/')
@app.get('/Recurring/')
@app.get('/Insights/')
@app.get('/Reports/')
@app.get('/Rules/')
@app.get('/Planning/')
@app.get('/Payments/')
@app.get('/Settings/')
def home(): return FileResponse(ROOT/'static'/'index.html')
@app.get('/apple-touch-icon.png')
@app.get('/apple-touch-icon-precomposed.png')
def touch_icon():return FileResponse(ROOT/'static'/'folio-icon-180.png')

app.mount('/static', GZipMiddleware(StaticFiles(directory=ROOT/'static'),minimum_size=1024,compresslevel=4),name='static')

def rows(c,sql,args=()): return [dict(r) for r in c.execute(sql,args)]

def check_ignore(v):
    if v not in ('','budget','everything'): raise HTTPException(422,'Invalid exclusion')

@app.get('/api/state')
def state():
    init()
    with db() as c:
        return {'demo':DEMO,'sandbox':SANDBOX,'live':LIVE,'accounts':rows(c,'SELECT * FROM accounts ORDER BY id'),'transactions':splits.attach(c,rows(c,'SELECT t.*,a.name account_name FROM register_transactions t JOIN accounts a ON a.id=t.account_id WHERE NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id) ORDER BY reporting_date DESC,t.id DESC')),'bills':rows(c,'SELECT * FROM bills ORDER BY due'),'audit':rows(c,'SELECT id,tx_id,changed_at FROM audit ORDER BY id DESC LIMIT 50')}

@app.post('/api/accounts')
def add_account(a:Account):
    if a.kind not in ('cash','credit','investment','asset','liability'): raise HTTPException(422,'Invalid account type')
    if a.kind in ('credit','liability') and a.balance>0: raise HTTPException(422,'Enter debt as a negative balance')
    init()
    with db() as c:
        return {'id':c.execute('INSERT INTO accounts(name,institution,kind,balance) VALUES(?,?,?,?)',(a.name,a.institution,a.kind,a.balance)).lastrowid}

@app.patch('/api/accounts/{id}')
def edit_account(id:int,a:Account):
    if a.kind not in ('cash','credit','investment','asset','liability') or (a.kind in ('credit','liability') and a.balance>0): raise HTTPException(422,'Invalid account type or balance')
    with db() as c:
        if c.execute('SELECT 1 FROM plaid_accounts WHERE local_id=?',(id,)).fetchone(): raise HTTPException(409,'Connected balances are managed by synchronization')
        if not c.execute('UPDATE accounts SET name=?,institution=?,kind=?,balance=? WHERE id=?',(a.name,a.institution,a.kind,a.balance,id)).rowcount: raise HTTPException(404,'Account not found')
    return {'ok':True}

@app.post('/api/transactions')
def add_tx(t:Tx):
    check_ignore(t.ignored); init()
    with db() as c:
        if not c.execute('SELECT 1 FROM accounts WHERE id=?',(t.account_id,)).fetchone(): raise HTTPException(422,'Account not found')
        id=c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags) VALUES(?,?,?,?,?,?,?,?)',(t.account_id,t.posted.isoformat(),t.merchant,t.amount,t.category,t.note,t.ignored,t.tags)).lastrowid
        from finance import apply_new_rule
        apply_new_rule(c,id)
        return {'id':id}

def edit_snapshot(c,id,include_date):
    row=c.execute('SELECT category,note,ignored,tags FROM transactions WHERE id=?',(id,)).fetchone()
    if not row:raise HTTPException(404,'Transaction not found')
    data=dict(row)
    if include_date:
        override=c.execute('SELECT reporting_date FROM tx_dates WHERE tx_id=?',(id,)).fetchone()
        data['reporting_date']=override[0] if override else None
    return data

def write_edit(c,id,data):
    c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?',
              (*[data[k] for k in ('category','note','ignored','tags')],id))
    if 'alias' in data:
        from finance import set_alias
        set_alias(c,id,data['alias'])
    if 'reporting_date' in data:
        if data['reporting_date'] is None:
            c.execute('DELETE FROM tx_dates WHERE tx_id=?',(id,))
        else:
            c.execute('INSERT OR REPLACE INTO tx_dates VALUES(?,?)',(id,data['reporting_date']))

@app.patch('/api/transactions/{id}')
def edit_tx(id:int,e:Edit):
    check_ignore(e.ignored)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        dated='reporting_date' in e.model_fields_set
        old=edit_snapshot(c,id,dated)
        new=e.model_dump(mode='json')
        if not dated:
            new.pop('reporting_date')
        elif new['reporting_date']==c.execute('SELECT posted FROM transactions WHERE id=?',(id,)).fetchone()[0]:
            new['reporting_date']=None
        if old!=new:
            write_edit(c,id,new)
            c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(id,json.dumps(old),json.dumps(new)))
    return {'ok':True}

class QuickLabel(BaseModel):
    field: Literal['category','tags']
    expected: str = Field(max_length=12000)
    value: str = Field(max_length=2000)

@app.patch('/api/transactions/{id}/quick-label')
def quick_label(id:int,v:QuickLabel):
    init()
    from workspace import catalog, tags_of
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT category,note,ignored,tags FROM transactions WHERE id=? AND NOT EXISTS (SELECT 1 FROM plaid_removed WHERE tx_id=?)',(id,id)).fetchone()
        if old is None: raise HTTPException(404,'Transaction not found')
        if splits.snapshot(c,id)['split']: raise HTTPException(409,'Use Edit split for allocated transactions')
        if old[v.field]!=v.expected: raise HTTPException(409,'Label changed. Reload and retry.')
        labels=catalog(c)
        if v.field=='category':
            value=v.value.strip()
            if value not in labels['categories'] and value!=old['category']: raise HTTPException(422,'Select an existing category')
        else:
            values=list(dict.fromkeys(tags_of(v.value)))
            if not set(values)<=set(labels['tags'])|set(tags_of(old['tags'])): raise HTTPException(422,'Select existing tags')
            value=', '.join(values)
        new=dict(old);new[v.field]=value
        if new!=dict(old):
            c.execute('UPDATE transactions SET '+v.field+'=? WHERE id=?',(value,id))
            c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(id,json.dumps(dict(old)),json.dumps(new)))
    return {'ok':True}

@app.post('/api/audit/{id}/undo')
def undo(id:int):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        a=c.execute('SELECT * FROM audit WHERE id=?',(id,)).fetchone()
        if a is None: raise HTTPException(404,'Change not found')
        if 'split' in json.loads(a['after_json']):
            if splits.snapshot(c,a['tx_id'])!=json.loads(a['after_json']):raise HTTPException(409,'Allocations changed since this edit')
            old=json.loads(a['before_json'])
            if not c.execute('SELECT 1 FROM transactions WHERE id=?',(a['tx_id'],)).fetchone():raise HTTPException(404,'Transaction not found')
            splits.restore(c,a['tx_id'],old)
            c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(a['tx_id'],a['after_json'],a['before_json']))
            return {'ok':True}
        after=json.loads(a['after_json'])
        current=edit_snapshot(c,a['tx_id'],'reporting_date' in after)
        if 'alias' in after:
            current['alias']=c.execute('SELECT alias FROM tx_identity WHERE tx_id=?',(a['tx_id'],)).fetchone()[0]
        if current!=after:
            raise HTTPException(409,'Transaction has changed since this edit')
        write_edit(c,a['tx_id'],json.loads(a['before_json']))
        c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(a['tx_id'],a['after_json'],a['before_json']))
    return {'ok':True}

@app.post('/api/bills')
def add_bill(b:Bill):
    init()
    with db() as c: return {'id':c.execute('INSERT INTO bills(name,amount,due,cadence,paid) VALUES(?,?,?,?,?)',(b.name,b.amount,b.due.isoformat(),b.cadence,b.paid)).lastrowid}

@app.patch('/api/bills/{id}')
def edit_bill(id:int,b:Bill):
    with db() as c:
        if not c.execute('UPDATE bills SET name=?,amount=?,due=?,cadence=?,paid=? WHERE id=?',(b.name,b.amount,b.due.isoformat(),b.cadence,b.paid,id)).rowcount: raise HTTPException(404,'Bill not found')
    return {'ok':True}

@app.post('/api/import/rocketmoney')
def import_csv(data:Import):
    if SANDBOX or LIVE: raise HTTPException(409,'CSV import is disabled in connected workspaces until reconciliation is supported')
    init(); reader=csv.DictReader(io.StringIO(data.text.lstrip('\ufeff')))
    required={'Date','Account Name','Institution Name','Name','Amount','Category'}
    if not required.issubset(reader.fieldnames or []): raise HTTPException(422,'Missing Rocket Money CSV headers')
    prepared=[]; errors=[]; occurrence={}
    for line,r in enumerate(reader,2):
        try:
            posted=date.fromisoformat(r['Date']).isoformat(); amount=Decimal(r['Amount'].replace(',',''))
            if not amount.is_finite() or amount*100 != (amount*100).to_integral_value() or abs(amount)>1000000000: raise ValueError('Invalid amount')
            amount=-int(amount*100) # Rocket Money exports expenses as positive; Folio uses signed cash flow.
            ignored=(r.get('Ignored From') or '').strip().lower(); check_ignore(ignored)
            acct=r['Account Name'].strip(); institution=r['Institution Name'].strip(); merchant=(r.get('Custom Name') or r['Name']).strip()
            if not acct or not merchant: raise ValueError('Missing account or merchant')
            account_key=json.dumps([institution,acct,r.get('Account Number') or '',r.get('Account Type') or ''])
            key=json.dumps([account_key,r.get('Original Date') or posted,amount,r.get('Description') or r['Name']])
            occurrence[key]=occurrence.get(key,0)+1
            tx_key=hashlib.sha256((key+'|'+str(occurrence[key])).encode()).hexdigest()
            prepared.append((account_key,acct,institution,'credit' if 'credit' in (r.get('Account Type') or '').lower() else 'cash',posted,merchant,amount,r['Category'] or 'Uncategorized',r.get('Note') or '',ignored,r.get('Transaction Tags') or '',tx_key))
        except (ValueError,InvalidOperation,TypeError,AttributeError,HTTPException): errors.append(line)
    if errors: raise HTTPException(422,{'message':'No records imported. Invalid rows found.','lines':errors[:30]})
    with db() as c:
        existing={r[0] for r in c.execute('SELECT external_key FROM transactions WHERE external_key IS NOT NULL')}
        fresh=[r for r in prepared if r[-1] not in existing]
        if data.confirm:
            for k,name,ins,kind,posted,merchant,amount,category,note,ignored,tags,txkey in fresh:
                c.execute('INSERT OR IGNORE INTO accounts(name,institution,kind,external_key) VALUES(?,?,?,?)',(name,ins,kind,k))
                account_id=c.execute('SELECT id FROM accounts WHERE external_key=?',(k,)).fetchone()[0]
                c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags,external_key) VALUES(?,?,?,?,?,?,?,?,?)',(account_id,posted,merchant,amount,category,note,ignored,tags,txkey))
        return {'rows':len(prepared),'new':len(fresh),'duplicates':len(prepared)-len(fresh),'imported':len(fresh) if data.confirm else 0,'warning':'Balances are not inferred from transaction history. Verify possible duplicates in overlapping exports.'}

@app.get('/api/export')
def export():
    init()
    with db() as c:
        data=rows(c,'SELECT posted,account_id,merchant,amount,category,note,ignored,tags,(SELECT parts FROM tx_splits WHERE tx_id=transactions.id) splits,(SELECT bank_amount FROM tx_splits WHERE tx_id=transactions.id) split_bank_amount,coalesce((SELECT reporting_date FROM tx_dates WHERE tx_id=transactions.id),posted) reporting_date FROM transactions WHERE NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=transactions.id) ORDER BY posted DESC')
    out=io.StringIO(); fields=['posted','account_id','merchant','amount','category','note','ignored','tags','splits','split_bank_amount','reporting_date']; w=csv.DictWriter(out,fieldnames=fields); w.writeheader()
    for r in data:
        r['amount']=str(Decimal(r['amount'])/100)
        # Protect spreadsheet users against imported formula strings.
        for k in ('merchant','category','note','tags'):
            if r[k].lstrip().startswith(('=','+','-','@')): r[k]="'"+r[k]
        w.writerow(r)
    return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="folio-transactions.csv"'})

from plaid_sync import install
install(app, db, init, lambda: SANDBOX, lambda: DB, lambda: LIVE)
from workspace import install as install_workspace
install_workspace(app, db, init, rows, lambda: {'demo':DEMO,'sandbox':SANDBOX,'live':LIVE})

from finance import install as install_finance
install_finance(app, db, init)
splits.install(app, db, init)
import gmail_orders
gmail_orders.install(app, db, init, lambda: LIVE)
import operations_health
operations_health.install(app,db,init,lambda: LIVE)
import planning, planning_ods
planning.install(app,db,init)
import cashflow
cashflow.install(app,db,init)
import alerts
alerts.install(app,db,init)
import insights
insights.install(app,db,init)
push.install(app,db,lambda: LIVE and os.getenv("FOLIO_HTTPS_ORIGIN","").startswith("https://"))

@app.get("/folio-worker.js")
def push_worker(): return FileResponse(ROOT/"static"/"folio-worker.js",media_type="application/javascript")
planning_ods.install(app,db,init)
import bill_intelligence
bill_intelligence.install(app,db,init,lambda:LIVE,lambda:DB)

if __name__=='__main__':
    import uvicorn
    from threading import Event, Thread
    from plaid_sync import automatic_interval, automatic_job, run_scheduler
    if LIVE:
        if (ROOT / 'data' / '.production-retired').exists():
            raise SystemExit('Production retired on this host; use the primary server.')
        configured_origin(os.getenv('FOLIO_HTTPS_ORIGIN', ''))
    init()
    minutes = automatic_interval()
    stop = Event()
    worker = None
    if minutes and (LIVE or SANDBOX):
        worker = Thread(target=run_scheduler, args=(stop, minutes, lambda: automatic_job(db, DB, init, live=LIVE, sandbox=SANDBOX)), daemon=True, name='folio-sync')
        worker.start()
    gmail_worker = None
    if LIVE and gmail_orders.configured():
        gmail_worker = Thread(target=run_scheduler, args=(stop, 30, lambda: gmail_orders.background(db, init, LIVE)), daemon=True, name='folio-gmail')
        gmail_worker.start()
    bill_workers=[]
    if LIVE and os.getenv("FOLIO_HTTPS_ORIGIN","").startswith("https://"):
        t=Thread(target=push.run,args=(stop,db),daemon=True,name="folio-push")
        t.start();bill_workers.append(t)
    if LIVE:
        for source,interval in (('proton',30),('gmail',30),('plaid',1440)):
            t=Thread(target=run_scheduler,args=(stop,interval,lambda source=source:bill_intelligence.background(db,init,lambda:DB,source)),daemon=True,name='folio-bills-'+source)
            t.start();bill_workers.append(t)
    try:
        uvicorn.run(app,host='127.0.0.1',port=8768,access_log=False,proxy_headers=False)
    finally:
        stop.set()
        if worker is not None:
            worker.join(timeout=2)
        if gmail_worker is not None:
            gmail_worker.join(timeout=2)
        for t in bill_workers:t.join(timeout=2)
