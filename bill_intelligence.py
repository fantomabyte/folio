"""Local read-only bill evidence and a manual payment queue. No payment APIs."""
import email, email.policy, hashlib, imaplib, json, os, re, shutil, ssl, subprocess, threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parseaddr
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel, Field
import gmail_orders, plaid_sync, planning

LOCK=threading.Lock()
MAX=10**11

def ensure(c):
    c.executescript('''CREATE TABLE IF NOT EXISTS bi_vendor(sender TEXT PRIMARY KEY, name TEXT NOT NULL, auto INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS bi_evidence(id TEXT PRIMARY KEY, source TEXT NOT NULL, sender TEXT NOT NULL, amount INTEGER, due TEXT, received TEXT NOT NULL, account INTEGER, detail TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'review', minimum INTEGER, statement_date TEXT, last_payment INTEGER, last_payment_date TEXT);
    CREATE TABLE IF NOT EXISTS bi_log(id INTEGER PRIMARY KEY, source TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS bi_prefill(evidence TEXT PRIMARY KEY REFERENCES bi_evidence(id), item INTEGER NOT NULL, period TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS bi_liability_map(account INTEGER PRIMARY KEY REFERENCES accounts(id), name TEXT NOT NULL, auto INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS bi_payment(id INTEGER PRIMARY KEY, period TEXT NOT NULL, src INTEGER NOT NULL REFERENCES accounts(id), dst INTEGER REFERENCES accounts(id), name TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0), merchant TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'ready', initiated TEXT, debit INTEGER UNIQUE, credit INTEGER UNIQUE, UNIQUE(period,src,dst,name,amount));''')

def rows(c,q,args=()):return [dict(r) for r in c.execute(q,args)]
def stamp():return datetime.now().astimezone().isoformat(timespec='seconds')
def cred_path():
    d=os.getenv('CREDENTIALS_DIRECTORY');return Path(d)/'folio-proton-imap' if d else None

def configured():
    p=cred_path();return bool(p and p.is_file())
def normalized(s):return ' '.join(str(s).casefold().split())
def positive_cents(v):
    try:
        n=Decimal(str(v))*100
        return int(n) if n.is_finite() and n==n.to_integral_value() and 0<n<=MAX else None
    except (InvalidOperation,ValueError,TypeError,OverflowError):return None

AMOUNT=re.compile(r'\b(?:total\s+amount\s+due|total\s+due|amount\s+due|payment\s+due|balance\s+due|total\s+payment\s+due)\s*[:\-]?\s*(?:USD\s*)?\$\s*([\d,]+\.\d{2})(?![\d.])',re.I)
DATE=re.compile(r'\b(?:payment\s+due\s+date|due\s+date|payment\s+due\s+on|due\s+on|due\s+by)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})\b',re.I)

def date_value(v):
    for f in ('%Y-%m-%d','%m/%d/%Y','%B %d %Y','%b %d %Y'):
        try:return datetime.strptime(str(v).replace(',',''),f).date().isoformat()
        except ValueError:pass
    return None

def extract(texts):
    amounts={positive_cents(m.group(1).replace(',','')) for t in texts for m in AMOUNT.finditer(t) if not re.search(r'\b(?:minimum|min\.?|past|previous|prior|last|overdue)\s+$',t[max(0,m.start()-30):m.start()],re.I)}-{None}
    dates={date_value(m) for t in texts for m in DATE.findall(t)}-{None}
    return (next(iter(amounts)) if len(amounts)==1 else None,next(iter(dates)) if len(dates)==1 else None, 'conflicting fields' if len(amounts)>1 or len(dates)>1 else 'explicit total and due date' if len(amounts)==len(dates)==1 else 'missing explicit total or due date')

def html_text(body):
    p=gmail_orders.ProductHTML();p.feed(body);return ''.join(p.text)

def pdf_text(raw):
    # Optional OS tool, no network fetches, no persistence. Encrypted/scanned PDFs remain review-only.
    if len(raw)>4*1024*1024 or not raw.startswith(b'%PDF-') or not shutil.which('pdftotext') or not shutil.which('prlimit'):return ''
    try:
        r=subprocess.run(['prlimit','--as=536870912','--cpu=5','--','pdftotext','-f','1','-l','3','-layout','-','-'],input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,check=True)
        return r.stdout[:250000].decode('utf-8','replace')
    except (OSError,subprocess.SubprocessError):return ''

def parse_mime(raw):
    msg=email.message_from_bytes(raw,policy=email.policy.default)
    sender=parseaddr(str(msg.get('From','')))[1].lower()
    texts=[]
    for part in msg.walk():
        kind=part.get_content_type()
        if kind in ('text/plain','text/html') and part.get_content_disposition()!='attachment':
            try:
                text=part.get_content()[:250000];texts.append(html_text(text) if kind=='text/html' else text)
            except (ValueError,LookupError,TypeError):continue
        elif kind=='application/pdf':texts.append(pdf_text(part.get_payload(decode=True) or b''))
    return sender,extract(texts)

def key(source,uid):return hashlib.sha256((source+':'+str(uid)).encode()).hexdigest()

def proton_messages(seen=frozenset()):
    p=cred_path()
    if not configured():raise RuntimeError('Proton credential not installed')
    d=json.loads(p.read_text())
    if (d.get('host'),d.get('port'),d.get('security'),d.get('folder'))!=('127.0.0.1',1143,'STARTTLS','Labels/Folio-Bills'):raise RuntimeError('Unexpected Proton configuration')
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.load_verify_locations(cadata=d['certificate'])
    with imaplib.IMAP4('127.0.0.1',1143,timeout=25) as mail:
        mail.starttls(ssl_context=ctx);mail.login(d['username'],d['password'])
        status,_=mail.select('Labels/Folio-Bills',readonly=True)
        if status!='OK':raise RuntimeError('Bill label unavailable')
        validity=mail.response('UIDVALIDITY')[1][0].decode()
        status,data=mail.uid('search',None,'ALL')
        if status!='OK':raise RuntimeError('Bill label search failed')
        for uid in reversed(data[0].split()[-100:]):
            eid=key('proton',validity+':'+uid.decode())
            if eid in seen:continue
            status,parts=mail.uid('fetch',uid,'(RFC822.SIZE INTERNALDATE)')
            if status!='OK':continue
            meta=b' '.join(x for x in parts if isinstance(x,bytes));size=re.search(rb'RFC822.SIZE (\d+)',meta);received=imaplib.Internaldate2tuple(meta)
            if not size or int(size[1])>8*1024*1024:continue
            status,parts=mail.uid('fetch',uid,'(BODY.PEEK[])')
            if status!='OK':continue
            raw=next((x[1] for x in parts if isinstance(x,tuple)),b'')
            if not raw or len(raw)>8*1024*1024:continue
            sender,(amount,due,detail)=parse_mime(raw)
            yield dict(id=eid,source='proton',sender=sender,amount=amount,due=due,received=date(*received[:3]).isoformat() if received else date.today().isoformat(),account=None,detail=detail)

def gmail_messages(seen=frozenset()):
    g=gmail_orders.GmailClient(json.loads(gmail_orders.credential_path().read_text()),label_name='Folio-Bills')
    cursor='';n=0
    while n<100:
        page=g.page('',cursor,size=min(20,100-n))
        for row in page.get('messages',[]):
            n+=1;eid=key('gmail',row['id'])
            if eid in seen:continue
            m=g.message(row['id'])
            if g.label not in m.get('labelIds',[]) or {'SPAM','TRASH'} & set(m.get('labelIds',[])):continue
            payload=m.get('payload',{});headers={h['name'].lower():h['value'] for h in payload.get('headers',[])};sender=parseaddr(headers.get('from',''))[1].lower()
            texts=[html_text(body) if mime=='text/html' else body for mime,body in gmail_orders.bodies(payload)]
            amount,due,detail=extract(texts)
            yield dict(id=eid,source='gmail',sender=sender,amount=amount,due=due,received=datetime.fromtimestamp(int(m['internalDate'])/1000,timezone.utc).date().isoformat(),account=None,detail=detail)
        cursor=page.get('nextPageToken','')
        if not cursor:break

def log(c,source,result):c.execute('INSERT INTO bi_log(source,result) VALUES(?,?)',(source,result))
def enabled(c,k):return bool(c.execute('SELECT 1 FROM meta WHERE key=? AND value=?',('bi_'+k,'1')).fetchone())
def store(c,r):
    r={**dict(minimum=None,statement_date=None,last_payment=None,last_payment_date=None),**r}
    c.execute('INSERT INTO bi_evidence(id,source,sender,amount,due,received,account,detail,minimum,statement_date,last_payment,last_payment_date) VALUES(:id,:source,:sender,:amount,:due,:received,:account,:detail,:minimum,:statement_date,:last_payment,:last_payment_date) ON CONFLICT(id) DO NOTHING',r)
    if r['source']=='plaid':c.execute('UPDATE bi_evidence SET received=:received,minimum=:minimum,statement_date=:statement_date,last_payment=:last_payment,last_payment_date=:last_payment_date WHERE id=:id',r)

def apply_evidence(c,eid,item_id,auto=False):
    e=c.execute('SELECT * FROM bi_evidence WHERE id=?',(eid,)).fetchone();i=c.execute('SELECT i.*,p.closed FROM pp_item i JOIN pp_period p ON p.start=i.period WHERE i.id=?',(item_id,)).fetchone()
    if not e or not i or i['closed'] or i['kind']!='bill' or e['status']!='review' or not e['amount'] or not e['due']:raise HTTPException(409,'Bill evidence or open bill item is unavailable')
    if not i['period']<=e['due']<=planning.end(i['period']).isoformat():raise HTTPException(409,'Due date is outside the selected paycheck period')
    if i['confirmed'] and auto:raise HTTPException(409,'Bill already confirmed')
    if e['source']=='plaid' and e['detail'].startswith('Statement balance'):raise HTTPException(409,'Credit statement balance is not an unpaid bill amount')
    c.execute('UPDATE pp_item SET amount=?,confirmed=1 WHERE id=?',(e['amount'],item_id));c.execute("UPDATE bi_evidence SET status='applied' WHERE id=?",(eid,));planning.audit(c,i['period'],'Confirm bill evidence',{'item':item_id,'evidence':eid,'old':i['amount'],'new':e['amount'],'source':e['source']})

def auto_apply(c):
    # Exact sender + explicit opt-in + unique unconfirmed bill in the matching period.
    for e in rows(c,"SELECT e.*,v.name FROM bi_evidence e JOIN bi_vendor v ON e.sender=v.sender WHERE e.status='review' AND v.auto=1 AND e.amount IS NOT NULL AND e.due IS NOT NULL AND e.source IN ('proton','gmail')"):
        if e['due']<date.today().isoformat():continue
        matches=[i for i in rows(c,"SELECT i.* FROM pp_item i JOIN pp_period p ON p.start=i.period WHERE p.closed IS NULL AND i.kind='bill'") if normalized(i['name'])==normalized(e['name']) and i['period']<=e['due']<=planning.end(i['period']).isoformat()]
        # Do not choose between conflicting evidence for the same vendor/date.
        conflicts=c.execute("SELECT count(DISTINCT amount) FROM bi_evidence WHERE sender=? AND due=? AND amount IS NOT NULL",(e['sender'],e['due'])).fetchone()[0]
        if len(matches)==1 and not matches[0]['confirmed'] and conflicts==1:
            # A From address is not proof of sender authenticity. Prefill an estimate,
            # never mark an unreviewed message as confirmed. Do not replace manual edits.
            i=matches[0]
            if c.execute('SELECT 1 FROM bi_prefill WHERE evidence=? OR (item=? AND period=?)',(e['id'],i['id'],i['period'])).fetchone():continue
            c.execute('UPDATE pp_item SET amount=? WHERE id=? AND confirmed=0',(e['amount'],i['id']))
            c.execute('INSERT INTO bi_prefill(evidence,item,period) VALUES(?,?,?)',(e['id'],i['id'],i['period']))
            planning.audit(c,i['period'],'Prefill unconfirmed bill',{'item':i['id'],'evidence':e['id'],'old':i['amount'],'new':e['amount']})

def sync_email(db,source,preview=False):
    generator=proton_messages if source=='proton' else gmail_messages
    with db() as c:seen=frozenset(r[0] for r in c.execute('SELECT id FROM bi_evidence WHERE source=?',(source,))) if not preview else frozenset()
    evidence=list(generator(seen));summary={'scanned':len(evidence),'complete':sum(bool(e['amount'] and e['due']) for e in evidence),'senders':sorted({e['sender'] for e in evidence if e['sender']})}
    if not preview:
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for e in evidence:store(c,e)
            auto_apply(c);log(c,source,f"Scanned {summary['scanned']}; complete {summary['complete']}")
    return summary

def liability_records(response,mappings):
    for typ in ('credit','mortgage','student','personal'):
        for row in response.get('liabilities',{}).get(typ) or []:
            aid=mappings.get(row.get('account_id'))
            if aid is None:continue
            field={'credit':'last_statement_balance','mortgage':'next_monthly_payment'}.get(typ,'next_payment_amount')
            amount=positive_cents(row.get(field));due=date_value(row.get('next_payment_due_date'))
            detail='Statement balance (not remaining due)' if typ=='credit' else 'Scheduled '+typ+' payment'
            if not amount and not due:continue
            yield dict(id=key('plaid',f"{aid}:{typ}:{due}:{amount}:{row.get('last_statement_issue_date')}"),source='plaid',sender='',amount=amount,due=due,received=date.today().isoformat(),account=aid,detail=detail,minimum=positive_cents(row.get('minimum_payment_amount')),statement_date=date_value(row.get('last_statement_issue_date')),last_payment=positive_cents(row.get('last_payment_amount')),last_payment_date=date_value(row.get('last_payment_date')))

def auto_liability(c,e):
    # Only fresh scheduled non-card payments, explicitly mapped by the user.
    if not e['detail'].startswith('Scheduled ') or not e['amount'] or not e['due'] or e['due']<date.today().isoformat():return
    mapping=c.execute('SELECT name FROM bi_liability_map WHERE account=? AND auto=1',(e['account'],)).fetchone()
    if not mapping:return
    matches=[i for i in rows(c,"SELECT i.* FROM pp_item i JOIN pp_period p ON p.start=i.period WHERE p.closed IS NULL AND i.kind='bill'") if normalized(i['name'])==normalized(mapping['name']) and i['period']<=e['due']<=planning.end(i['period']).isoformat()]
    if len(matches)!=1 or matches[0]['confirmed']:return
    if c.execute('SELECT status FROM bi_evidence WHERE id=?',(e['id'],)).fetchone()[0]!='review':return
    if c.execute('SELECT count(DISTINCT amount) FROM bi_evidence WHERE account=? AND due=? AND amount IS NOT NULL',(e['account'],e['due'])).fetchone()[0]!=1:return
    apply_evidence(c,e['id'],matches[0]['id'],True)

def sync_liabilities(db,dbpath):
    if not plaid_sync.PRODUCTION or os.getenv('FOLIO_CONFIRM_FREE_TRIAL')!='YES':raise RuntimeError('Free Trial confirmation required')
    with db() as c:items=rows(c,'SELECT item_id,token FROM plaid_items')
    successes=errors=0
    for item in items:
        try:
            with plaid_sync.LOCK:
                token=plaid_sync.cipher(dbpath).decrypt(item['token']).decode();response=plaid_sync.call('/liabilities/get',access_token=token)
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                maps=dict(c.execute('SELECT provider_id,local_id FROM plaid_accounts WHERE item_id=?',(item['item_id'],)).fetchall())
                for e in liability_records(response,maps):
                    store(c,e);auto_liability(c,e)
                log(c,'plaid','Liabilities retrieved');successes+=1
        except plaid_sync.PlaidError as exc:
            with db() as c:log(c,'plaid','Unavailable: '+re.sub(r'[^A-Z0-9_]','',str(exc.code))[:80]);errors+=1
        except Exception:
            with db() as c:log(c,'plaid','Liabilities retrieval failed');errors+=1
    return {'successes':successes,'errors':errors}

def reconcile(c):
    # Posted candidates only; no auto-clear on one-sided or ambiguous transfers.
    for p in rows(c,"SELECT * FROM bi_payment WHERE state='initiated'"):
        start=p['initiated'][:10];stop=(date.fromisoformat(start)+timedelta(days=14)).isoformat()
        def candidates(a,n):
            return rows(c,"SELECT id,merchant,posted FROM transactions t WHERE account_id=? AND amount=? AND posted BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id) AND external_key LIKE 'plaid:%' AND NOT EXISTS(SELECT 1 FROM bi_payment WHERE debit=t.id OR credit=t.id)",(a,n,start,stop))
        deb=candidates(p['src'],-p['amount']);cre=candidates(p['dst'],p['amount']) if p['dst'] else []
        if p['dst'] and len(deb)==len(cre)==1 and abs((date.fromisoformat(deb[0]['posted'])-date.fromisoformat(cre[0]['posted'])).days)<=3:
            # Exact amounts are only suggestions. User verifies both sides before recording.
            yield dict(payment=p['id'],debit=deb[0]['id'],credit=cre[0]['id'],debit_detail=deb[0],credit_detail=cre[0])
        elif not p['dst'] and p['merchant']:
            deb=[d for d in deb if normalized(d['merchant'])==normalized(p['merchant'])]
            if len(deb)==1:yield dict(payment=p['id'],debit=deb[0]['id'],credit=None,debit_detail=deb[0],credit_detail=None)

class Switch(BaseModel):source:str;enabled:bool;confirm_trial:bool=False
class Vendor(BaseModel):sender:str=Field(min_length=3,max_length=254);name:str=Field(min_length=1,max_length=200);auto:bool=False
class LiabilityMap(BaseModel):account:int;name:str=Field(min_length=1,max_length=200);auto:bool=False
class Apply(BaseModel):evidence:str;item:int;confirm:bool=False
class NewBill(BaseModel):
    evidence:str;period:date;name:str=Field(min_length=1,max_length=200);category:str=Field(min_length=1,max_length=200);account:int;confirm:bool=False
class Dismiss(BaseModel):evidence:str
class Queue(BaseModel):period:date;index:int=Field(ge=0);bill:bool=False;amount:int=Field(gt=0,le=MAX);src:int;dst:int|None=None;name:str=Field(min_length=1,max_length=300);merchant:str=Field(default='',max_length=200)
class Action(BaseModel):id:int;action:str;debit:int|None=None;credit:int|None=None

def estimate(c,i):
    prior=[r['amount'] for r in rows(c,"SELECT i.amount,i.name FROM pp_item i JOIN pp_period p ON p.start=i.period WHERE p.closed IS NOT NULL AND i.kind='bill' AND i.confirmed=1 AND i.period<? ORDER BY i.period DESC LIMIT 300",(i['period'],)) if normalized(r['name'])==normalized(i['name'])][:3]
    return round(sum(prior)/len(prior)) if prior else None

def evidence_list(c):
    result=rows(c,'SELECT * FROM bi_evidence ORDER BY received DESC,id LIMIT 300')
    for e in result:
        e['prefilled']=bool(c.execute('SELECT 1 FROM bi_prefill WHERE evidence=?',(e['id'],)).fetchone())
        e['previous']=None
        if e['due'] and e['amount'] and e['sender']:
            prior=c.execute("SELECT amount FROM bi_evidence WHERE sender=? AND due<? AND status='applied' AND amount IS NOT NULL ORDER BY due DESC LIMIT 1",(e['sender'],e['due'])).fetchone()
            if prior:e['previous']=prior[0]
    return result

def install(app,db,init,live,dbpath):
    @app.get('/api/bill-intelligence')
    def index():
        init()
        with db() as c:
            return {'configured':{'proton':configured(),'gmail':gmail_orders.configured(),'plaid':live()},'enabled':{s:enabled(c,s) for s in ('proton','gmail','plaid')},'vendors':rows(c,'SELECT * FROM bi_vendor ORDER BY name'),'liability_maps':rows(c,'SELECT * FROM bi_liability_map ORDER BY name'),'evidence':evidence_list(c),'items':[{**i,'historical_estimate':estimate(c,i)} for i in rows(c,"SELECT i.* FROM pp_item i JOIN pp_period p ON p.start=i.period WHERE p.closed IS NULL AND i.kind='bill' ORDER BY period,name")],'periods':rows(c,'SELECT start FROM pp_period WHERE closed IS NULL ORDER BY start DESC'),'payments':rows(c,'SELECT * FROM bi_payment ORDER BY id DESC LIMIT 300'),'matches':list(reconcile(c)),'log':rows(c,'SELECT * FROM bi_log ORDER BY id DESC LIMIT 30')}
    @app.post('/api/bill-intelligence/sync')
    def sync(v:Switch):
        init()
        if not live() or v.source not in ('proton','gmail','plaid'):raise HTTPException(422,'Live source required')
        if not LOCK.acquire(False):raise HTTPException(409,'Bill synchronization already running')
        try:
            if v.source=='plaid':
                if not v.confirm_trial:raise HTTPException(422,'Confirm free Trial before retrieving liabilities')
                return sync_liabilities(db,dbpath())
            return sync_email(db,v.source,preview=not v.enabled)
        except HTTPException:raise
        except Exception:raise HTTPException(502,'Bill source unavailable; check connection and label') from None
        finally:LOCK.release()
    @app.post('/api/bill-intelligence/enable')
    def enable(v:Switch):
        init()
        if not live() or v.source not in ('proton','gmail','plaid') or v.source=='plaid' and v.enabled and not v.confirm_trial:raise HTTPException(422,'Live source and Trial confirmation required')
        with db() as c:c.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('bi_'+v.source,str(int(v.enabled))))
        return {'ok':True}
    @app.post('/api/bill-intelligence/vendor')
    def vendor(v:Vendor):
        init();sender=v.sender.strip().lower()
        if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',sender) or not v.name.strip():raise HTTPException(422,'Exact sender address and bill name required')
        with db() as c:c.execute('INSERT OR REPLACE INTO bi_vendor VALUES(?,?,?)',(sender,v.name.strip(),int(v.auto)))
        return {'ok':True}
    @app.post('/api/bill-intelligence/liability-map')
    def liability_map(v:LiabilityMap):
        init()
        with db() as c:
            planning.account(c,v.account,'liability')
            if not v.name.strip():raise HTTPException(422,'Bill name required')
            c.execute('INSERT OR REPLACE INTO bi_liability_map VALUES(?,?,?)',(v.account,v.name.strip(),int(v.auto)))
        return {'ok':True}
    @app.post('/api/bill-intelligence/apply')
    def apply(v:Apply):
        if not v.confirm:raise HTTPException(422,'Explicit confirmation required')
        init()
        with db() as c:c.execute('BEGIN IMMEDIATE');apply_evidence(c,v.evidence,v.item)
        return {'ok':True}
    @app.post('/api/bill-intelligence/create-bill')
    def create_bill(v:NewBill):
        if not v.confirm:raise HTTPException(422,'Explicit confirmation required')
        init();start=v.period.isoformat();name=v.name.strip();category=v.category.strip()
        if not name or not category:raise HTTPException(422,'Name and category required')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');planning.period(c,start,True);planning.account(c,v.account,'cash')
            e=c.execute('SELECT * FROM bi_evidence WHERE id=?',(v.evidence,)).fetchone()
            if not e or not e['amount'] or e['amount']<=0 or e['amount']>MAX:raise HTTPException(409,'Bill evidence amount unavailable')
            if any(normalized(i[0])==normalized(name) for i in c.execute("SELECT name FROM pp_item WHERE period=? AND kind='bill'",(start,))):raise HTTPException(409,'A bill with this name already exists in the period. Select it instead.')
            id=c.execute("INSERT INTO pp_item(period,name,kind,category,account,amount,confirmed) VALUES(?,?,'bill',?,?,?,0)",(start,name,category,v.account,e['amount'])).lastrowid
            # Validation and confirmation happen in the same transaction. Any failure rolls back the new item.
            apply_evidence(c,v.evidence,id)
        return {'ok':True,'id':id}
    @app.post('/api/bill-intelligence/dismiss')
    def dismiss(v:Dismiss):
        init()
        with db() as c:
            if not c.execute("UPDATE bi_evidence SET status='dismissed' WHERE id=? AND status='review'",(v.evidence,)).rowcount:raise HTTPException(409,'Evidence not available')
        return {'ok':True}
    @app.post('/api/bill-intelligence/queue')
    def queue(v:Queue):
        init();start=v.period.isoformat()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');planning.period(c,start,True);d=planning.dashboard(c,start)
            if d['issues'] or d['warnings']:raise HTTPException(409,'Resolve planning issues and warnings first')
            options=[{'from':i['account'],'to':None,'amount':i['amount'],'reason':i['name']} for i in d['items'] if i['kind']=='bill' and i['confirmed']] if v.bill else d['moves']
            if v.index>=len(options) or (options[v.index]['amount'],options[v.index]['from'],options[v.index]['to'],options[v.index]['reason'])!=(v.amount,v.src,v.dst,v.name):raise HTTPException(409,'Plan changed; reload before queuing')
            m=options[v.index]
            if c.execute('SELECT 1 FROM bi_payment WHERE period=? AND src=? AND dst IS ? AND name=?',(start,m['from'],m['to'],m['reason'])).fetchone():raise HTTPException(409,'Payment already queued; review it before creating another')
            c.execute('INSERT INTO bi_payment(period,src,dst,name,amount,merchant) VALUES(?,?,?,?,?,?)',(start,m['from'],m['to'],m['reason'],m['amount'],v.merchant.strip()))
        return {'ok':True}
    @app.post('/api/bill-intelligence/payment')
    def action(v:Action):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p=c.execute('SELECT * FROM bi_payment WHERE id=?',(v.id,)).fetchone()
            if not p:raise HTTPException(404,'Payment unavailable')
            if v.action=='initiate' and p['state']=='ready':
                planning.period(c,p['period'],True);d=planning.dashboard(c,p['period'])
                options=d['moves']+[{'from':i['account'],'to':None,'amount':i['amount'],'reason':i['name']} for i in d['items'] if i['kind']=='bill' and i['confirmed']]
                if d['issues'] or d['warnings'] or not any((x['from'],x['to'],x['amount'],x['reason'])==(p['src'],p['dst'],p['amount'],p['name']) for x in options):raise HTTPException(409,'Plan changed; check your existing payment and update the queue')
                c.execute("UPDATE bi_payment SET state='initiated',initiated=? WHERE id=?",(stamp(),v.id))
            elif v.action=='cancel' and p['state']=='ready':c.execute('DELETE FROM bi_payment WHERE id=?',(v.id,))
            elif v.action=='verify' and p['state']=='initiated':
                m=next((m for m in reconcile(c) if m['payment']==v.id),None)
                if not m or (m['debit'],m['credit'])!=(v.debit,v.credit):raise HTTPException(409,'Candidate changed or unavailable; review again')
                c.execute("UPDATE bi_payment SET state='verified',debit=?,credit=? WHERE id=?",(m['debit'],m['credit'],v.id))
            else:raise HTTPException(409,'Invalid payment state')
        return {'ok':True}

def background(db,init,dbpath,source):
    if not LOCK.acquire(False):return
    try:
        init()
        with db() as c:
            if not enabled(c,source):return
        if source=='plaid':sync_liabilities(db,dbpath)
        else:sync_email(db,source)
    except Exception:
        with db() as c:log(c,source,'Background synchronization failed; check source configuration')
    finally:LOCK.release()
