"""Read-only Plaid adapter with explicit Trial opt-in. No money movement endpoints."""
import json, os, re, threading, logging, hashlib
from datetime import date, timedelta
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
ENDPOINTS = {'/link/token/create','/item/public_token/exchange','/accounts/get','/transactions/sync','/transactions/get','/liabilities/get'}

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
    c.execute('''CREATE TABLE IF NOT EXISTS folio_deposit_types(
        account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        subtype TEXT NOT NULL CHECK(subtype IN ('checking','savings')))''')
    c.execute('CREATE TABLE IF NOT EXISTS plaid_accounts(item_id TEXT NOT NULL REFERENCES plaid_items(item_id), provider_id TEXT NOT NULL, local_id INTEGER UNIQUE NOT NULL REFERENCES accounts(id), PRIMARY KEY(item_id,provider_id))')
    c.execute("CREATE TABLE IF NOT EXISTS plaid_card_suffix(external_key TEXT PRIMARY KEY, suffix TEXT NOT NULL CHECK(length(suffix)=4 AND suffix NOT GLOB '*[^0-9]*'))")
    c.execute('CREATE TABLE IF NOT EXISTS plaid_removed(tx_id INTEGER PRIMARY KEY REFERENCES transactions(id))')
    c.execute('CREATE TABLE IF NOT EXISTS plaid_sync_status(item_id TEXT PRIMARY KEY REFERENCES plaid_items(item_id), attempted_at TEXT NOT NULL, error_code TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS plaid_retry(item_id TEXT PRIMARY KEY REFERENCES plaid_items(item_id), failures INTEGER NOT NULL)')
    # Holds are not transactions: they are excluded from balances and spending reports.
    c.execute('''CREATE TABLE IF NOT EXISTS plaid_backfill_review(
        external_key TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES plaid_items(item_id),
        account_id INTEGER NOT NULL REFERENCES accounts(id), posted TEXT NOT NULL,
        merchant TEXT NOT NULL, amount INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('held','removed','unavailable')),
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    c.execute('CREATE INDEX IF NOT EXISTS plaid_backfill_item_status ON plaid_backfill_review(item_id,status)')
    c.execute('''CREATE TABLE IF NOT EXISTS plaid_backfill_resolution(
        external_key TEXT PRIMARY KEY, tx_id INTEGER NOT NULL REFERENCES transactions(id),
        action TEXT NOT NULL CHECK(action IN ('separate','link')),
        original_account INTEGER, original_posted TEXT, before_json TEXT,
        held_json TEXT NOT NULL, after_json TEXT NOT NULL,
        resolved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def historical_cutoffs(c):
    # Include deferred Rocket Money history, not only inserted transactions.
    # Otherwise a late Plaid backfill could preempt a deferred source row.
    query = "SELECT account_id,posted FROM transactions WHERE substr(external_key,1,3)='rm:' UNION ALL SELECT original_account,original_posted FROM plaid_backfill_resolution WHERE action='link'"
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rm_sources'").fetchone():
        query += " UNION ALL SELECT json_extract(s.source_json,'$.target_id'), MAX(json_extract(s.source_json,'$.posted'), json_extract(s.source_json,'$.original_date')) FROM rm_sources s JOIN rm_batch b ON b.id=s.batch_id WHERE b.status='applied' AND json_extract(s.source_json,'$.target_id') IS NOT NULL"
    return {r[0]: (date.fromisoformat(r[1]) + timedelta(days=3)).isoformat()
            for r in c.execute('SELECT account_id,MAX(posted) FROM ('+query+') GROUP BY account_id')}


def hold_backfill(c, item_id, values):
    account_id, posted, merchant, amount, key = values
    c.execute("""INSERT INTO plaid_backfill_review(external_key,item_id,account_id,posted,merchant,amount,status)
        VALUES(?,?,?,?,?,?,'held') ON CONFLICT(external_key) DO UPDATE SET
        account_id=excluded.account_id,posted=excluded.posted,merchant=excluded.merchant,
        amount=excluded.amount,status='held',updated_at=CURRENT_TIMESTAMP""",
        (key,item_id,account_id,posted,merchant,amount))

def review_digest(row):
    return hashlib.sha256(json.dumps(dict(row), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def review_candidates(c, held):
    return [dict(r) for r in c.execute("""SELECT t.* FROM transactions t
        WHERE t.account_id=? AND t.posted=? AND t.amount=?
        AND substr(t.external_key,1,3)='rm:'
        AND t.merchant=? COLLATE NOCASE
        AND NOT EXISTS(SELECT 1 FROM plaid_removed p WHERE p.tx_id=t.id)
        ORDER BY t.id LIMIT 21""", (held['account_id'],held['posted'],held['amount'],held['merchant']))]


def next_backfill(c):
    held=c.execute("SELECT * FROM plaid_backfill_review WHERE status='held' ORDER BY posted,external_key LIMIT 1").fetchone()
    if held is None: return {'pending':0,'record':None,'candidates':[]}
    candidates=review_candidates(c,held)
    return {'pending':c.execute("SELECT COUNT(*) FROM plaid_backfill_review WHERE status='held'").fetchone()[0],
            'record':dict(held), 'revision':review_digest(held),
            'candidates':[dict(r,revision=review_digest(r)) for r in candidates[:20]],
            'truncated':len(candidates)>20}


class BackfillDecision(BaseModel):
    external_key: str = Field(min_length=1,max_length=1024)
    revision: str = Field(min_length=64,max_length=64)
    action: str
    target_id: int | None = None
    target_revision: str | None = None


def resolve_backfill(c, decision):
    # Caller holds the sync lock and a SQLite write transaction.
    held=c.execute("SELECT * FROM plaid_backfill_review WHERE external_key=? AND status='held'",(decision.external_key,)).fetchone()
    if held is None or review_digest(held)!=decision.revision:
        raise HTTPException(409,'Review record changed; refresh and review again')
    if c.execute('SELECT 1 FROM transactions WHERE external_key=?',(decision.external_key,)).fetchone():
        raise HTTPException(409,'Bank transaction already exists')
    if c.execute('SELECT 1 FROM plaid_backfill_resolution WHERE external_key=?',(decision.external_key,)).fetchone():
        raise HTTPException(409,'Already resolved')
    old=None
    if decision.action=='link':
        old=next((r for r in review_candidates(c,held) if r['id']==decision.target_id),None)
        if old is None or review_digest(old)!=decision.target_revision:
            raise HTTPException(409,'Historical candidate changed or is not an exact match')
        txid=old['id']
        # Preserve the local transaction ID and all user metadata. Subsequent sync uses the provider key.
        c.execute('UPDATE transactions SET external_key=?,merchant=? WHERE id=?',(held['external_key'],held['merchant'],txid))
    elif decision.action=='separate' and decision.target_id is None and decision.target_revision is None:
        txid=c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,external_key) VALUES(?,?,?,?,?)',
                        tuple(held[k] for k in ('account_id','posted','merchant','amount','external_key'))).lastrowid
    else:
        raise HTTPException(422,'Invalid review action')
    after=c.execute('SELECT * FROM transactions WHERE id=?',(txid,)).fetchone()
    c.execute('INSERT INTO plaid_backfill_resolution(external_key,tx_id,action,original_account,original_posted,before_json,held_json,after_json) VALUES(?,?,?,?,?,?,?,?)',
              (held['external_key'],txid,decision.action,old['account_id'] if old else None,old['posted'] if old else None,
               json.dumps(old,ensure_ascii=False) if old else None,json.dumps(dict(held),ensure_ascii=False),json.dumps(dict(after),ensure_ascii=False)))
    c.execute('DELETE FROM plaid_backfill_review WHERE external_key=?',(held['external_key'],))
    return {'resolved':True,'tx_id':txid,'action':decision.action}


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

def card_suffix(t):
    """Conservative sub-account mask extraction; never assume the parent card was used."""
    owner=t.get('account_owner') or ''
    desc=t.get('original_description') or ''
    # Accept only a four-digit owner mask or a masked/explicitly labelled card ending.
    # Names, dates, full account numbers and arbitrary merchant digits are not masks.
    owner=owner if isinstance(owner,str) else ''
    desc=desc if isinstance(desc,str) else ''
    found=set()
    if re.fullmatch(r'[0-9]{4}',owner.strip()):found.add(owner.strip())
    if re.fullmatch(r'[^\d]+\s+[0-9]{4}',owner.strip()):found.add(owner.strip()[-4:])
    found.update(re.findall(r'(?:[*Xx•]{2,}\s*|\b(?:card|ending(?:\s+in)?|last\s*4)\s*(?:ending(?:\s+in)?\s*|#\s*|[*Xx•]+\s*)?)([0-9]{4})(?![0-9])',owner,re.I))
    # In merchant descriptions require a card/ending label, not a generic masked number.
    found.update(re.findall(r'\b(?:card|card\s+ending(?:\s+in)?)\s*[:#-]?\s*(?:[*Xx•]+\s*)?([0-9]{4})(?![0-9])',desc,re.I))
    return next(iter(found)) if len(found)==1 else None


def collect(token, original):
    for attempt in range(3):
        cursor=original; changes=[]
        try:
            for _ in range(1000):
                params={'access_token':token,'count':500,'options':{'include_original_description':True}}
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
        count={'added':0,'modified':0,'removed':0,'skipped':0,'accounts':0,'backfill_held':0,'backfill_pending':0}
        prefix='plaid:'+item_id+':'
        with db() as c:
            for a in accounts:
                parsed=account_data(a)
                if parsed is None: count['skipped']+=1; continue
                kind,balance=parsed; provider=a['account_id']; key=prefix+provider
                name=a['name']+(' •'+a['mask'] if a.get('mask') else '')
                c.execute('INSERT INTO accounts(name,institution,kind,balance,external_key) VALUES(?,?,?,?,?) ON CONFLICT(external_key) DO UPDATE SET name=excluded.name,kind=excluded.kind,balance=excluded.balance',(name,item['institution'],kind,balance,key))
                local=c.execute('SELECT id FROM accounts WHERE external_key=?',(key,)).fetchone()[0]
                subtype=a.get('subtype')
                if kind=='cash' and subtype in ('checking','savings'):
                    c.execute('INSERT OR REPLACE INTO folio_deposit_types VALUES(?,?)',(local,subtype))
                elif kind!='cash' or subtype:
                    c.execute('DELETE FROM folio_deposit_types WHERE account_id=?',(local,))
                c.execute('INSERT OR IGNORE INTO plaid_accounts VALUES(?,?,?)',(item_id,provider,local)); count['accounts']+=1
            mappings=dict(c.execute('SELECT provider_id,local_id FROM plaid_accounts WHERE item_id=?',(item_id,)).fetchall())
            credit_ids={r[0] for r in c.execute("SELECT id FROM accounts WHERE kind='credit'")}
            cutoffs=historical_cutoffs(c)
            for page in pages:
                for t in page['added']+page['modified']:
                    key=prefix+t['transaction_id']
                    held=c.execute('SELECT 1 FROM plaid_backfill_review WHERE external_key=?',(key,)).fetchone()
                    # Do not import pending charges; posted replacements are independent IDs.
                    if t.get('pending') or t.get('iso_currency_code')!='USD' or t['account_id'] not in mappings:
                        if held:
                            c.execute("UPDATE plaid_backfill_review SET status='unavailable',updated_at=CURRENT_TIMESTAMP WHERE external_key=?",(key,))
                        count['skipped']+=1; continue
                    old=c.execute('SELECT id FROM transactions WHERE external_key=?',(key,)).fetchone()
                    merchant=t.get('merchant_name') or t.get('name') or 'Unknown merchant'
                    values=(mappings[t['account_id']],date.fromisoformat(t['date']).isoformat(),merchant,-cents(t['amount']),key)
                    if values[0] in credit_ids and (suffix:=card_suffix(t)) is not None:
                        c.execute('INSERT OR REPLACE INTO plaid_card_suffix VALUES(?,?)',(key,suffix))
                    else:
                        c.execute('DELETE FROM plaid_card_suffix WHERE external_key=?',(key,))
                    if held and old:
                        raise PlaidError('BACKFILL_ID_CONFLICT')
                    if held or (not old and values[1] <= cutoffs.get(values[0], '')):
                        hold_backfill(c,item_id,values)
                        count['backfill_held']+=1; continue
                    c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,external_key) VALUES(?,?,?,?,?) ON CONFLICT(external_key) DO UPDATE SET account_id=excluded.account_id,posted=excluded.posted,merchant=excluded.merchant,amount=excluded.amount',values)
                    local=c.execute('SELECT id FROM transactions WHERE external_key=?',(key,)).fetchone()[0]
                    c.execute('DELETE FROM plaid_removed WHERE tx_id=?',(local,)); count['modified' if old else 'added']+=1
                    if not old:
                        from finance import ensure_schema as ensure_finance_schema, apply_new_rule
                        ensure_finance_schema(c)
                        description=t.get('original_description') or t.get('name') or ''
                        if description:
                            c.execute('INSERT INTO tx_identity(tx_id,description) VALUES(?,?)',(local,description))
                        apply_new_rule(c,local)
                for t in page['removed']:
                    key=prefix+t['transaction_id']
                    c.execute('DELETE FROM plaid_card_suffix WHERE external_key=?',(key,))
                    c.execute("UPDATE plaid_backfill_review SET status='removed',updated_at=CURRENT_TIMESTAMP WHERE external_key=?",(key,))
                    local=c.execute('SELECT id FROM transactions WHERE external_key=?',(key,)).fetchone()
                    if local: count['removed']+=c.execute('INSERT OR IGNORE INTO plaid_removed VALUES(?)',(local[0],)).rowcount
            count['backfill_pending']=c.execute("SELECT COUNT(*) FROM plaid_backfill_review WHERE item_id=? AND status='held'",(item_id,)).fetchone()[0]
            c.execute('UPDATE plaid_items SET cursor=?,synced_at=CURRENT_TIMESTAMP WHERE item_id=?',(cursor,item_id))
            from amazon_orders import after_sync
            after_sync(c)
            from finance import ensure_schema as ensure_finance_schema, capture
            ensure_finance_schema(c)
            capture(c)
        return count


def retrieve_card_suffixes(db,dbpath,item_id):
    """Bounded metadata-only retrieval against already-initialized Transactions Items."""
    with LOCK:
        with db() as c:
            item=c.execute('SELECT token,synced_at FROM plaid_items WHERE item_id=?',(item_id,)).fetchone()
            if not item:raise HTTPException(404,'Existing institution not found')
            if not item['synced_at']:raise HTTPException(409,'Sync the existing institution first')
            mappings=dict(c.execute("SELECT p.provider_id,p.local_id FROM plaid_accounts p JOIN accounts a ON a.id=p.local_id WHERE p.item_id=? AND a.kind='credit'",(item_id,)))
        if not mappings:return {'scanned':0,'matched':0,'identified':0}
        token=cipher(dbpath).decrypt(item['token']).decode()
        if not token.startswith('access-'+mode()+'-'):raise HTTPException(409,'Wrong Plaid token environment')
        finish=date.today();start=finish-timedelta(days=89);offset=0;found={};seen=set();matched=0
        # Only request known credit accounts; no new Item or product is initialized.
        for _ in range(20):
            result=call('/transactions/get',access_token=token,start_date=start.isoformat(),end_date=finish.isoformat(),options={'account_ids':list(mappings),'count':500,'offset':offset,'include_original_description':True})
            transactions=result['transactions']
            for t in transactions:
                if t['transaction_id'] in seen:continue
                seen.add(t['transaction_id'])
                if t.get('pending') or t.get('iso_currency_code')!='USD' or t['account_id'] not in mappings:continue
                suffix=card_suffix(t)
                if suffix:found['plaid:'+item_id+':'+t['transaction_id']]=(mappings[t['account_id']],suffix)
                else:found['plaid:'+item_id+':'+t['transaction_id']]=(mappings[t['account_id']],None)
            offset+=len(transactions)
            if offset>=result['total_transactions']:break
            if not transactions:raise PlaidError('CARD_SUFFIX_PAGINATION_INCOMPLETE')
        else:raise PlaidError('CARD_SUFFIX_PAGINATION_LIMIT')
        identified=0
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for key,(account,suffix) in found.items():
                if not c.execute("SELECT 1 FROM transactions t WHERE external_key=? AND account_id=? AND NOT EXISTS(SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id)",(key,account)).fetchone():continue
                matched+=1
                if suffix:
                    c.execute('INSERT OR REPLACE INTO plaid_card_suffix VALUES(?,?)',(key,suffix));identified+=1
                else:c.execute('DELETE FROM plaid_card_suffix WHERE external_key=?',(key,))
        return {'scanned':len(seen),'matched':matched,'identified':identified}


def automatic_interval():
    """Disabled by default. Limit the frequency of unattended requests."""
    raw = os.getenv('FOLIO_AUTO_SYNC_MINUTES', '0')
    try:
        minutes = int(raw)
    except ValueError:
        raise RuntimeError('FOLIO_AUTO_SYNC_MINUTES must be 0 or 60-1440') from None
    if minutes != 0 and not 60 <= minutes <= 1440:
        raise RuntimeError('FOLIO_AUTO_SYNC_MINUTES must be 0 or 60-1440')
    return minutes


def error_code(exc):
    # Never persist provider messages, tokens, account data or tracebacks.
    if isinstance(exc, PlaidError) and isinstance(exc.code, str) and re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}', exc.code):
        return exc.code
    if isinstance(exc, HTTPException) and exc.status_code == 404:
        return 'CONNECTION_NOT_FOUND'
    return 'LOCAL_SYNC_ERROR'


def sync_recorded(db, dbpath, item_id):
    """Serialize manual and unattended requests; keep failures separate from cursor state."""
    with LOCK:
        with db() as c:
            if not c.execute('SELECT 1 FROM plaid_items WHERE item_id=?', (item_id,)).fetchone():
                raise HTTPException(404, 'Plaid connection not found')
            c.execute('INSERT INTO plaid_sync_status(item_id,attempted_at,error_code) VALUES(?,CURRENT_TIMESTAMP,?) ON CONFLICT(item_id) DO UPDATE SET attempted_at=CURRENT_TIMESTAMP,error_code=excluded.error_code', (item_id, 'SYNC_INTERRUPTED'))
        try:
            result = sync(db, dbpath, item_id)
        except Exception as exc:
            code = error_code(exc)
            with db() as c:
                c.execute('UPDATE plaid_sync_status SET error_code=? WHERE item_id=?', (code, item_id))
                from operations_health import record
                record(c,'Plaid','error',code)
                c.execute('INSERT INTO plaid_retry VALUES(?,1) ON CONFLICT(item_id) DO UPDATE SET failures=MIN(5,failures+1)',(item_id,))
            raise PlaidError(code) from None
        with db() as c:
            c.execute('UPDATE plaid_sync_status SET error_code=NULL WHERE item_id=?', (item_id,))
            from operations_health import record
            record(c,'Plaid','ok')
            c.execute('DELETE FROM plaid_retry WHERE item_id=?',(item_id,))
        return result


def sync_all(db, dbpath, *, automatic=False):
    """Continue past individual failures; auto mode skips failed or recently synced Items."""
    results = []
    with LOCK:
        with db() as c:
            items = c.execute('SELECT i.item_id, i.synced_at, s.error_code, s.attempted_at FROM plaid_items i LEFT JOIN plaid_sync_status s ON i.item_id=s.item_id ORDER BY i.item_id').fetchall()
        for item in items:
            item_id = item['item_id']
            if automatic:
                if item['error_code']:
                    retryable={'INTERNAL_SERVER_ERROR','INSTITUTION_DOWN','INSTITUTION_NOT_RESPONDING','RATE_LIMIT_EXCEEDED','PRODUCT_NOT_READY'}
                    with db() as c:
                        failures=c.execute('SELECT failures FROM plaid_retry WHERE item_id=?',(item_id,)).fetchone()
                        wait=min(7*1440,max(720,automatic_interval())*2**max(0,(failures[0] if failures else 1)-1))
                        due=c.execute("SELECT attempted_at <= datetime('now', ?) FROM plaid_sync_status WHERE item_id=?",(f'-{wait} minutes',item_id)).fetchone()[0]
                    if item['error_code'] not in retryable or not due:
                        results.append({'item_id': item_id, 'status': 'paused'})
                        continue
                # A recent successful manual sync already satisfies this interval.
                with db() as c:
                    recent = c.execute("SELECT synced_at > datetime('now', ?) FROM plaid_items WHERE item_id=?", (f'-{automatic_interval()} minutes', item_id)).fetchone()[0]
                if recent:
                    results.append({'item_id': item_id, 'status': 'recent'})
                    continue
            try:
                counts = sync_recorded(db, dbpath, item_id)
                results.append({'item_id': item_id, 'status': 'ok', **counts})
            except Exception as exc:
                results.append({'item_id': item_id, 'status': 'error', 'error_code': error_code(exc)})
    return {'results': results, 'succeeded': sum(r['status']=='ok' for r in results), 'failed': sum(r['status']=='error' for r in results)}


def automatic_job(db, dbpath, init, *, live, sandbox):
    if not (live or sandbox) or not configured() or not automatic_interval():
        return None
    if live and os.getenv('FOLIO_CONFIRM_FREE_TRIAL') != 'YES':
        return None
    init()
    return sync_all(db, dbpath, automatic=True)


def run_scheduler(stop, minutes, job):
    # No immediate sync on startup. Shutdown interrupts the wait, not an active DB write.
    while not stop.wait(minutes * 60):
        try:
            job()
        except Exception:
            # Stop on an unexpected local failure rather than silently hammering the provider.
            logging.getLogger(__name__).error("Automatic sync stopped after a local failure; restart Folio after checking the workspace.")
            return

class CardSuffixRequest(BaseModel):
    confirm_trial:bool=False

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
        with db() as c: return {'sandbox':sandbox(),'live':live(),'configured':configured(),'auto_sync_minutes':automatic_interval(),'items':[dict(r) for r in c.execute("SELECT i.item_id,i.institution,i.synced_at,s.attempted_at,s.error_code,(SELECT COUNT(*) FROM plaid_backfill_review b WHERE b.item_id=i.item_id AND b.status='held') AS backfill_pending,EXISTS(SELECT 1 FROM plaid_accounts p JOIN accounts a ON a.id=p.local_id WHERE p.item_id=i.item_id AND a.kind='credit') AS has_credit FROM plaid_items i LEFT JOIN plaid_sync_status s ON i.item_id=s.item_id ORDER BY i.institution") ]}
    @app.get('/api/plaid/backfill/next')
    def backfill_next():
        if not (sandbox() or live()): raise HTTPException(403,'Start a dedicated Plaid workspace')
        init()
        with db() as c: return next_backfill(c)
    @app.post('/api/plaid/backfill/resolve')
    def backfill_resolve(decision:BackfillDecision):
        if not (sandbox() or live()): raise HTTPException(403,'Start a dedicated Plaid workspace')
        init()
        with LOCK, db() as c:
            c.execute('BEGIN IMMEDIATE')
            return resolve_backfill(c,decision)
    @app.post('/api/plaid/link')
    def link():
        require()
        if live():
            with db() as c:
                if c.execute('SELECT COUNT(*) FROM plaid_items').fetchone()[0]>=10: raise HTTPException(409,'Local connection limit reached')
        r=safe(lambda:call('/link/token/create',client_name='Folio' if live() else 'Folio Sandbox',user={'client_user_id':'folio-local-'+mode()},products=['transactions'],country_codes=['US'],language='en',transactions={'days_requested':90}))
        return {'link_token':r['link_token']}
    @app.post('/api/plaid/liabilities-consent/{item_id}')
    def liabilities_consent(item_id: str):
        require()
        # Link update mode: never exchange a public token or create another Item.
        with LOCK:
            with db() as c:
                row=c.execute('SELECT token FROM plaid_items WHERE item_id=?',(item_id,)).fetchone()
            if row is None: raise HTTPException(404,'Existing institution not found')
            token=cipher(dbpath()).decrypt(row['token']).decode()
            if not token.startswith('access-'+mode()+'-'): raise HTTPException(409,'Wrong Plaid token environment')
            r=safe(lambda:call('/link/token/create',client_name='Folio' if live() else 'Folio Sandbox',user={'client_user_id':'folio-local-'+mode()},access_token=token,additional_consented_products=['liabilities'],country_codes=['US'],language='en'))
        return {'link_token':r['link_token']}
    @app.post('/api/plaid/card-suffixes/{item_id}')
    def card_suffixes(item_id:str,v:CardSuffixRequest):
        require()
        if live() and not v.confirm_trial:raise HTTPException(422,'Confirm free Trial plan first')
        return safe(lambda:retrieve_card_suffixes(db,dbpath(),item_id))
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
        require(); return safe(lambda:sync_recorded(db,dbpath(),item_id))
    @app.post('/api/plaid/sync-all')
    def sync_every_item():
        require(); return sync_all(db,dbpath())
