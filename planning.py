"""Local paycheck planning. All amounts are integer cents; no payment execution."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import re
import json
from typing import Literal
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
import splits

SCHEMA = '''
CREATE TABLE IF NOT EXISTS cash_minimum(account INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, cents INTEGER NOT NULL CHECK(cents>=0));
CREATE TABLE IF NOT EXISTS pp_period(start TEXT PRIMARY KEY, paycheck INTEGER NOT NULL, source INTEGER NOT NULL REFERENCES accounts(id), clearing INTEGER NOT NULL REFERENCES accounts(id), lookback INTEGER NOT NULL DEFAULT 28, closed TEXT, snapshot TEXT);
CREATE TABLE IF NOT EXISTS pp_deposit(period TEXT PRIMARY KEY REFERENCES pp_period(start), tx_id INTEGER UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS pp_done(period TEXT REFERENCES pp_period(start), task TEXT NOT NULL, signature TEXT NOT NULL, PRIMARY KEY(period,task));
CREATE TABLE IF NOT EXISTS pp_route(period TEXT REFERENCES pp_period(start), card INTEGER REFERENCES accounts(id), payer INTEGER REFERENCES accounts(id), PRIMARY KEY(period,card));
CREATE TABLE IF NOT EXISTS pp_item(id INTEGER PRIMARY KEY, period TEXT NOT NULL REFERENCES pp_period(start), name TEXT NOT NULL, kind TEXT NOT NULL, category TEXT NOT NULL, account INTEGER NOT NULL REFERENCES accounts(id), amount INTEGER NOT NULL, confirmed INTEGER NOT NULL, autopay INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pp_budget(period TEXT REFERENCES pp_period(start), category TEXT NOT NULL, amount INTEGER NOT NULL, PRIMARY KEY(period,category));
CREATE TABLE IF NOT EXISTS pp_funding(tx_id INTEGER PRIMARY KEY REFERENCES transactions(id), period TEXT NOT NULL REFERENCES pp_period(start), fingerprint TEXT NOT NULL, parts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pp_reimbursement(id INTEGER PRIMARY KEY, period TEXT NOT NULL REFERENCES pp_period(start), person TEXT NOT NULL, description TEXT NOT NULL, account INTEGER NOT NULL REFERENCES accounts(id), expected INTEGER NOT NULL, received INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pp_goal(account INTEGER PRIMARY KEY REFERENCES accounts(id), target INTEGER NOT NULL, contribution INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pp_debt(account INTEGER PRIMARY KEY REFERENCES accounts(id), apr_bps INTEGER NOT NULL, payment INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pp_archive(start TEXT PRIMARY KEY, record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pp_audit(id INTEGER PRIMARY KEY, period TEXT, action TEXT NOT NULL, detail TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS pp_funding_period ON pp_funding(period);
'''

TRANSFERS = {'internal transfer','internal transfers','savings transfer','savings transfers','credit card payment','credit card payments'}
MAX = 100_000_000_000


def ensure(c):
    for statement in SCHEMA.split(';'):
        if statement.strip(): c.execute(statement)
    if 'autopay' not in {column[1] for column in c.execute('PRAGMA table_info(pp_item)')}:
        c.execute('ALTER TABLE pp_item ADD COLUMN autopay INTEGER NOT NULL DEFAULT 0')


def rows(c,sql,args=()): return [dict(r) for r in c.execute(sql,args)]
def fail(msg,code=422): raise HTTPException(code,msg)
def day(s):
    try: return date.fromisoformat(s)
    except (ValueError,TypeError): fail('Invalid period date')
def end(start): return day(start)+timedelta(days=13)
def account(c,id,kind):
    a=c.execute('SELECT * FROM accounts WHERE id=? AND kind=?',(id,kind)).fetchone()
    if a is None: fail('Select a valid '+kind+' account')
    return a

def period(c,start,edit=False):
    p=c.execute('SELECT * FROM pp_period WHERE start=?',(start,)).fetchone()
    if p is None: fail('Period not found',404)
    if edit and p['closed']: fail('Reopen this period before editing',409)
    return dict(p)

def audit(c,start,action,detail):
    c.execute('INSERT INTO pp_audit(period,action,detail) VALUES(?,?,?)',(start,action,json.dumps(detail,ensure_ascii=False,sort_keys=True)))

def fingerprint(t):
    return hashlib.sha256(json.dumps([t['account_id'],t['posted'],t['amount'],[(x['amount'],x['category'],x['ignored']) for x in tx_parts(t)]],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def tx_parts(t):
    return t['splits'] if t.get('splits') and not t.get('split_stale') else [dict(amount=t['amount'],category=t['category'],ignored=t['ignored'])]

def valid_card(t):
    return not t.get('split_stale') and t['amount']!=0 and all(p['category'].strip().lower() not in TRANSFERS for p in tx_parts(t))

def tx(c,id):
    q=rows(c,"SELECT t.*,a.name account_name FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=? AND a.kind='credit' AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id)",(id,))
    return splits.attach(c,q)[0] if q else None


def payoff(balance,apr_bps,payment):
    remaining=max(0,-balance);interest=0
    if not remaining:return {'months':0,'interest':0}
    for m in range(1,601):
        charge=int((Decimal(remaining)*apr_bps/120000).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
        if payment<=charge:return {'months':None,'interest':None}
        interest+=charge;remaining-=min(remaining,payment-charge)
        if remaining<=0:return {'months':m,'interest':interest}
    return {'months':None,'interest':None}


def deposits(c,start,p):
    return rows(c,"SELECT id,posted,merchant,amount FROM transactions t WHERE account_id=? AND amount>0 AND posted BETWEEN ? AND ? AND lower(category) NOT IN ('internal transfer','internal transfers','savings transfer','savings transfers') AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id) AND NOT EXISTS(SELECT 1 FROM pp_deposit WHERE tx_id=t.id AND period<>?) ORDER BY posted,t.id",(p['source'],(day(start)-timedelta(days=3)).isoformat(),end(start).isoformat(),start))

def reconcile(c,start,tasks,done,items):
    """Derive matches from current bank records. Never mutate transactions."""
    legs=defaultdict(list)
    for r in rows(c,"""SELECT id,account_id,posted,amount,category,merchant FROM transactions t
            WHERE posted BETWEEN ? AND ? AND external_key GLOB 'plaid:*' AND ignored!='everything'
            AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id)
            AND NOT EXISTS(SELECT 1 FROM pp_deposit WHERE tx_id=t.id)
            AND NOT EXISTS(SELECT 1 FROM tx_splits WHERE tx_id=t.id)""",
            (start,min(end(start),date.today()).isoformat())):
        cat=r['category'].strip().lower()
        if cat in ('internal transfer','internal transfers','savings transfer','savings transfers') or (
                cat=='uncategorized' and re.search(r'\b(?:transfer|xfer|transfr)\s+(?:from|to)\b',r['merchant'],re.I)):
            legs[r['account_id'],r['amount']].append(r)
    routes=[t for t in tasks if t['kind']=='Transfer']
    uses=defaultdict(int)
    for t in routes:
        uses[t['source'],-t['amount']]+=1
        uses[t['destination'],t['amount']]+=1
    for item in items:
        if item['autopay'] and item['kind']=='contribution':
            uses[item['account'],item['amount']]+=1
            # A scheduled withdrawal could also explain a matching debit.
            for src in {t['source'] for t in routes}:
                uses[src,-item['amount']]+=1
    for t in routes:
        debit=(t['source'],-t['amount'])
        credit=(t['destination'],t['amount'])
        a,b=legs[debit],legs[credit]
        if done.get(t['key'])=='skip:'+t['signature']:
            t.update(changed=False,status='dismissed')
            continue
        if t['changed'] or not (a or b):continue
        if len(a)>1 or len(b)>1 or uses[debit]>1 or uses[credit]>1:
            t['status']='review'
        elif not a or not b:
            t['status']='debit' if a else 'credit'
        elif abs((day(a[0]['posted'])-day(b[0]['posted'])).days)>3:
            t['status']='review'
        else:
            t.update(status='verified' if t['complete'] else 'matched',complete=True,evidence=[
                {k:r[k] for k in ('id','posted','amount','account_id')} for r in (a[0],b[0])])


def checklist(c,start,moves,items,names):
    done=dict(c.execute('SELECT task,signature FROM pp_done WHERE period=?',(start,)))
    tasks=[]
    def add(key,kind,src,dst,parts):
        signature=hashlib.sha256(json.dumps(sorted(parts)).encode()).hexdigest()
        tasks.append(dict(key=key,kind=kind,source=src,destination=dst,
                          amount=sum(n for _,n in parts),signature=signature,
                          complete=done.get(key)==signature,changed=key in done and done[key]!=signature))
    groups=defaultdict(list)
    for m in moves:
        groups[m['from'],m['to']].append((m['reason'],m['amount']))
    for (src,dst),parts in groups.items():
        kind='Card payment' if names[dst]['kind']=='credit' else 'Transfer'
        add(f'route-{src}-{dst}',kind,src,dst,parts)
    for item in items:
        if item['kind']=='bill' and not item['autopay'] and item['amount']>0:
            add(f"bill-{item['id']}-{item['account']}",'Bill',item['account'],item['name'],[(item['name'],item['amount'])])
    reconcile(c,start,tasks,done,items)
    return tasks

class Completion(BaseModel):
    signature:str
    complete:bool

class Deposit(BaseModel):
    id:int
    amount:int

def dashboard(c,start,search='',offset=0):
    p=period(c,start)
    if p['closed']:
        d=json.loads(p['snapshot']);d['period']['closed']=p['closed'];d['archived_snapshot']=True
        return d
    stop=end(start).isoformat(); earliest=(day(start)-timedelta(days=p['lookback'])).isoformat()
    accounts=rows(c,'SELECT id,name,institution,kind,balance FROM accounts ORDER BY name,id'); names={a['id']:a for a in accounts}
    routes={r['card']:r['payer'] for r in rows(c,'SELECT card,payer FROM pp_route WHERE period=?',(start,))}
    items=rows(c,'SELECT * FROM pp_item WHERE period=? ORDER BY kind,id',(start,))
    reimbursements=rows(c,'SELECT * FROM pp_reimbursement WHERE period=? ORDER BY id',(start,))
    budgets=rows(c,'SELECT category,amount FROM pp_budget WHERE period=? ORDER BY category',(start,))
    assignments=[]; issues=[]; groups=defaultdict(int); category_actual=defaultdict(int); funds=defaultdict(int); card_totals=defaultdict(int)
    for f in rows(c,'SELECT * FROM pp_funding WHERE period=? ORDER BY tx_id',(start,)):
        t=tx(c,f['tx_id']);parts=json.loads(f['parts']);stale=not t or not valid_card(t) or fingerprint(t)!=f['fingerprint'] or any(names.get(a['account'],{}).get('kind')!='cash' for a in parts)
        assignments.append({'id':f['tx_id'],'transaction':t,'parts':parts,'stale':stale})
        if stale:issues.append('Funding allocation for transaction #'+str(f['tx_id'])+' needs review.');continue
        for a in parts:
            n=a['amount'];aid=a['account'];card=t['account_id'];groups[(card,aid)]+=n;funds[aid]+=n;card_totals[card]+=n
            part=tx_parts(t)[a['part']]
            if aid==p['source'] and part['ignored'] not in ('budget','everything'): category_actual[part['category']]+=n
    # Cash purchases already posted during the period count as actual spending,
    # never as a second proposed transfer. Plan items are planned, not posted.
    moves=[];delta=defaultdict(int); planned=0;planned_categories=defaultdict(int);to_bills=0;to_other=0
    def move(src,dst,n,reason,automatic=False):
        if n<=0 or src==dst:return
        # Automatic contributions affect projections but need no manual transfer.
        if not automatic:
            moves.append({'from':src,'to':dst,'amount':n,'reason':reason})
        delta[src]-=n;delta[dst]+=n
    if names.get(p['source'],{}).get('kind')!='cash' or names.get(p['clearing'],{}).get('kind')!='cash':issues.append('Paycheck or clearing account needs review.')
    for item in items:
        n=item['amount'];aid=item['account'];planned+=n;planned_categories[item['category']]+=n
        if aid==p['clearing']:to_bills+=n
        else:to_other+=n
        if names.get(aid,{}).get('kind')!='cash':issues.append('Plan item account needs review.');continue
        if not item['confirmed']:issues.append('Confirm plan item: '+item['name'])
        move(p['source'],aid,n,item['name'],item['kind']=='contribution' and item['autopay'])
        if item['kind']=='bill':delta[aid]-=n # projected future external payment, not a bank transfer
    for (card,aid),n in sorted(groups.items()):
        payer=routes.get(card,p['clearing'])
        if aid==p['source']:
            if payer==p['clearing']:to_bills+=n
            else:to_other+=n
        if names.get(payer,{}).get('kind')!='cash':issues.append('Card payment account needs review.');continue
        if n<0:issues.append('Net credit for '+names[aid]['name']+' on '+names[card]['name']+'; review allocation.');continue
        move(aid,payer,n,'Fund '+names[card]['name'])
    for card,n in sorted(card_totals.items()):
        payer=routes.get(card,p['clearing'])
        if n>0 and names.get(payer,{}).get('kind')=='cash':move(payer,card,n,'Pay selected charges on '+names[card]['name'])
    # The paycheck itself may already be included in current bank balances.
    # Never add it to projections a second time.
    tasks=checklist(c,start,moves,items,names)
    matched=set()
    for task in tasks:
        for leg in task.get('evidence',[]):
            matched.add(leg['id'])
            delta[leg['account_id']]-=leg['amount']
    direct=0
    for r in rows(c,"SELECT id,amount,category,ignored FROM effective_transactions t WHERE account_id=? AND posted BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id)",(p['source'],start,min(stop,date.today().isoformat()))):
        if r['id'] in matched or r['category'].strip().lower() in TRANSFERS or r['ignored'] in ('everything','budget'):continue
        if r['amount']<0:direct-=r['amount'];category_actual[r['category']]-=r['amount']
    debit_alloc=funds[p['source']];used=planned+debit_alloc+direct
    for b in budgets:
        b['actual']=category_actual[b['category']];b['remaining']=b['amount']-b['actual'];b['planned']=planned_categories[b['category']];b['remaining_after_plan']=b['remaining']-b['planned']
    for a in accounts:a['projected']=a['balance']+delta[a['id']]
    warnings=[]
    if p['paycheck']-used<0:warnings.append('Planned paycheck allocations exceed the paycheck.')
    for a in accounts:
        if a['kind']=='cash' and a['projected']<0:warnings.append('Projected negative cash balance: '+a['name'])
    for card,n in card_totals.items():
        if n>max(0,-names[card]['balance']):warnings.append('Selected charges exceed current outstanding balance on '+names[card]['name']+'. Verify payment amount.')
    where="a.kind='credit' AND t.amount!=0 AND t.posted BETWEEN ? AND ? AND t.posted<=? AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=t.id) AND NOT EXISTS(SELECT 1 FROM pp_funding f WHERE f.tx_id=t.id)"
    args=[earliest,stop,date.today().isoformat()]
    if search:where+=' AND (instr(lower(t.merchant),lower(?))>0 OR instr(lower(a.name),lower(?))>0)';args.extend([search,search])
    # Candidate paging is over raw rows; excluded transfer/payment rows are filtered after split inspection.
    total=c.execute('SELECT count(*) FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE '+where,args).fetchone()[0]
    candidates=splits.attach(c,rows(c,'SELECT t.*,a.name account_name FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE '+where+' ORDER BY t.posted DESC,t.id DESC LIMIT 100 OFFSET ?',(*args,offset)))
    candidates=[t for t in candidates if valid_card(t)]
    for t in candidates:
        t['fingerprint']=fingerprint(t);t['fund_parts']=tx_parts(t)
        previous=c.execute("SELECT f.parts FROM pp_funding f JOIN transactions x ON x.id=f.tx_id JOIN pp_period p ON p.start=f.period WHERE p.closed IS NOT NULL AND f.period<? AND x.account_id=? AND lower(x.merchant)=lower(?) ORDER BY f.period DESC,f.tx_id DESC LIMIT 1",(start,t['account_id'],t['merchant'])).fetchone()
        choices={x['account'] for x in json.loads(previous[0])} if previous else set()
        tags={tag.strip().casefold() for tag in (t.get('tags') or '').split(',') if tag.strip()}
        tag_matches={a['id'] for a in accounts if a['kind']=='cash' and (a['name'].split(' •')[0].strip().casefold() in tags or a['name'].strip().casefold() in tags)}
        # Category-split tags can differ: only preselect if all recognized tag hints agree.
        for part in t.get('splits',[]):
            part_tags={tag.strip().casefold() for tag in (part.get('tags') or '').split(',') if tag.strip()}
            tag_matches.update(a['id'] for a in accounts if a['kind']=='cash' and (a['name'].split(' •')[0].strip().casefold() in part_tags or a['name'].strip().casefold() in part_tags))
        prior=next(iter(choices)) if len(choices)==1 and names.get(next(iter(choices)),{}).get('kind')=='cash' else None
        if len(tag_matches)==1 and (prior is None or prior in tag_matches):
            t['suggested_source']=next(iter(tag_matches));t['suggestion_reason']='Matching account tag'
        elif not tag_matches and prior is not None:
            t['suggested_source']=prior;t['suggestion_reason']='Previous closed-period merchant allocation'
        else:t['suggested_source']=None;t['suggestion_reason']='No unambiguous funding hint'

    for a in assignments:
        if a['transaction']:
            a['transaction']['fingerprint']=fingerprint(a['transaction']);a['transaction']['fund_parts']=tx_parts(a['transaction'])
    payroll=deposits(c,start,p)
    linked=c.execute('SELECT tx_id FROM pp_deposit WHERE period=?',(start,)).fetchone()
    selected=linked[0] if linked else None
    if linked and not any(t['id']==selected and t['amount']==p['paycheck'] for t in payroll):
        issues.append('Linked paycheck changed or is unavailable. Choose another deposit or unlink it.')
    return {'period':p,'selected_deposit':selected,'tasks':tasks,'end':stop,'accounts':accounts,'routes':routes,'items':items,'reimbursements':reimbursements,'budgets':budgets,'assignments':assignments,'candidates':candidates,'candidate_total':total,'offset':offset,'payroll_candidates':payroll,'funds':dict(funds),'cards':dict(card_totals),'moves':moves,'issues':issues,'warnings':warnings,'buckets':{'to_bills':to_bills,'to_other':to_other,'already_spent':direct},'totals':{'paycheck':p['paycheck'],'planned':planned,'debit_allocated':debit_alloc,'direct_spending':direct,'remaining':p['paycheck']-used,'card_charges':sum(card_totals.values())},'archived_snapshot':False}


class Config(BaseModel):
    start:date;paycheck:int=Field(strict=True,ge=0,le=MAX);source:int;clearing:int;lookback:int=Field(default=28,ge=0,le=365);copy_from:date|None=None
class Route(BaseModel):card:int;payer:int
class Item(BaseModel):
    name:str=Field(min_length=1,max_length=200);kind:Literal['bill','contribution'];category:str=Field(default='Uncategorized',max_length=200);account:int;amount:int=Field(strict=True,gt=0,le=MAX);confirmed:bool=False;autopay:bool=False
class Budget(BaseModel):category:str=Field(min_length=1,max_length=200);amount:int=Field(strict=True,ge=0,le=MAX)
class Allocation(BaseModel):part:int=Field(ge=0,le=49);account:int;amount:int=Field(strict=True,ge=-MAX,le=MAX)
class Funding(BaseModel):fingerprint:str=Field(min_length=64,max_length=64);parts:list[Allocation]=Field(min_length=1,max_length=100)
class Reimbursement(BaseModel):
    person:str=Field(min_length=1,max_length=100);description:str=Field(min_length=1,max_length=200);account:int;expected:int=Field(strict=True,gt=0,le=MAX);received:int=Field(strict=True,ge=0,le=MAX)
class BulkEntry(BaseModel):id:int;fingerprint:str=Field(min_length=64,max_length=64)
class BulkFunding(BaseModel):account:int;selected:list[BulkEntry]=Field(min_length=1,max_length=100)
class Goal(BaseModel):account:int;target:int=Field(strict=True,gt=0,le=MAX);contribution:int=Field(strict=True,ge=0,le=MAX)
class Debt(BaseModel):account:int;apr_bps:int=Field(strict=True,ge=0,le=10000);payment:int=Field(strict=True,gt=0,le=MAX)
class Close(BaseModel):confirm:bool=False


def install(app,db,init):
    @app.get('/api/planning')
    def index():
        init()
        with db() as c:
            goals=rows(c,'SELECT g.*,a.name,a.balance FROM pp_goal g JOIN accounts a ON a.id=g.account ORDER BY a.name')
            debts=rows(c,'SELECT d.*,a.name,a.balance FROM pp_debt d JOIN accounts a ON a.id=d.account ORDER BY a.name')
            for d in debts:d.update(payoff(d['balance'],d['apr_bps'],d['payment']))
            archive=[json.loads(r['record']) for r in c.execute('SELECT record FROM pp_archive ORDER BY start DESC')]
            closed=[json.loads(r['snapshot'])['totals'] for r in c.execute('SELECT snapshot FROM pp_period WHERE closed IS NOT NULL')]
            def avg(values):return round(sum(values)/len(values)) if values else None
            averages={'workbook':avg([r['allocated'] for r in archive if r['allocated'] is not None]),'folio':avg([r['paycheck']-r['remaining'] for r in closed]),'workbook_count':sum(r['allocated'] is not None for r in archive),'folio_count':len(closed)}
            return {'averages':averages,'periods':rows(c,'SELECT start,paycheck,source,clearing,lookback,closed FROM pp_period ORDER BY start DESC'),'accounts':rows(c,'SELECT id,name,kind,balance FROM accounts ORDER BY name'),'goals':goals,'debts':debts,'history':archive,'audit':rows(c,'SELECT id,period,action,at FROM pp_audit ORDER BY id DESC LIMIT 40')}
    @app.post('/api/planning/period')
    def create(v:Config):
        init();start=v.start.isoformat()
        if not 1901<=v.start.year<=9998:fail('Unsupported period year')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');account(c,v.source,'cash');account(c,v.clearing,'cash')
            if c.execute('SELECT 1 FROM pp_period WHERE start BETWEEN ? AND ?',((v.start-timedelta(days=13)).isoformat(),end(start).isoformat())).fetchone():fail('Paycheck periods cannot overlap',409)
            c.execute('INSERT INTO pp_period(start,paycheck,source,clearing,lookback) VALUES(?,?,?,?,?)',(start,v.paycheck,v.source,v.clearing,v.lookback))
            if v.copy_from:
                old=v.copy_from.isoformat();period(c,old)
                c.execute('INSERT INTO pp_item(period,name,kind,category,account,amount,confirmed,autopay) SELECT ?,name,kind,category,account,amount,0,autopay FROM pp_item WHERE period=?',(start,old))
                c.execute('INSERT INTO pp_budget SELECT ?,category,amount FROM pp_budget WHERE period=?',(start,old))
                c.execute('INSERT INTO pp_route SELECT ?,card,payer FROM pp_route WHERE period=?',(start,old))
            audit(c,start,'Create period',v.model_dump(mode='json'))
        return {'start':start}
    @app.get('/api/planning/period/{start}')
    def get(start:str,q:str=Query('',max_length=200),offset:int=Query(0,ge=0,le=100000)):
        init()
        with db() as c:return dashboard(c,start,q,offset)
    @app.put('/api/planning/period/{start}')
    def update(start:str,v:Config):
        init()
        if start!=v.start.isoformat():fail('Period start cannot be changed')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');old=period(c,start,True);account(c,v.source,'cash');account(c,v.clearing,'cash')
            if old['source']!=v.source or old['paycheck']!=v.paycheck:
                c.execute('DELETE FROM pp_deposit WHERE period=?',(start,))
            c.execute('UPDATE pp_period SET paycheck=?,source=?,clearing=?,lookback=? WHERE start=?',(v.paycheck,v.source,v.clearing,v.lookback,start));audit(c,start,'Update period',{'before':old,'after':v.model_dump(mode='json')})
        return {'ok':True}
    @app.put('/api/planning/period/{start}/route')
    def route(start:str,v:Route):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);account(c,v.card,'credit');account(c,v.payer,'cash');c.execute('INSERT OR REPLACE INTO pp_route VALUES(?,?,?)',(start,v.card,v.payer));audit(c,start,'Card payment route',v.model_dump())
        return {'ok':True}
    @app.post('/api/planning/period/{start}/item')
    def add_item(start:str,v:Item):return save_item(start,v)
    @app.put('/api/planning/period/{start}/item/{id}')
    def edit_item(start:str,id:int,v:Item):return save_item(start,v,id)
    def save_item(start,v,id=None):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);account(c,v.account,'cash');args=(v.name.strip(),v.kind,v.category.strip(),v.account,v.amount,int(v.confirmed),int(v.autopay))
            if not args[0] or not args[2]:fail('Name and category required')
            if id is None:id=c.execute('INSERT INTO pp_item(period,name,kind,category,account,amount,confirmed,autopay) VALUES(?,?,?,?,?,?,?,?)',(start,*args)).lastrowid
            elif not c.execute('UPDATE pp_item SET name=?,kind=?,category=?,account=?,amount=?,confirmed=?,autopay=? WHERE period=? AND id=?',(*args,start,id)).rowcount:fail('Item not found',404)
            audit(c,start,'Save plan item',{'id':id,**v.model_dump()})
        return {'id':id}
    @app.delete('/api/planning/period/{start}/item/{id}')
    def delete_item(start:str,id:int):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);c.execute('DELETE FROM pp_item WHERE period=? AND id=?',(start,id));audit(c,start,'Remove plan item',{'id':id})
        return {'ok':True}
    @app.put('/api/planning/period/{start}/deposit')
    def choose_deposit(start:str,v:Deposit):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            p=period(c,start,True)
            if not any(t['id']==v.id and t['amount']==v.amount for t in deposits(c,start,p)):
                fail('Deposit unavailable, changed or already used. Refresh and retry.',409)
            c.execute('DELETE FROM pp_deposit WHERE period=?',(start,))
            c.execute('INSERT INTO pp_deposit VALUES(?,?)',(start,v.id))
            c.execute('UPDATE pp_period SET paycheck=? WHERE start=?',(v.amount,start))
            audit(c,start,'Select paycheck',v.model_dump())
        return {'ok':True}

    @app.delete('/api/planning/period/{start}/deposit')
    def unlink(start:str):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            period(c,start,True)
            c.execute('DELETE FROM pp_deposit WHERE period=?',(start,))
            audit(c,start,'Unlink paycheck',{})
        return {'ok':True}

    @app.put('/api/planning/period/{start}/task/{key}')
    def mark(start:str,key:str,v:Completion):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            period(c,start,True)
            d=dashboard(c,start)
            task=next((t for t in d['tasks'] if t['key']==key and t['signature']==v.signature),None)
            if not task:
                fail('Plan changed. Refresh before marking this payment.',409)
            c.execute('DELETE FROM pp_done WHERE period=? AND task=?',(start,key))
            if v.complete:c.execute('INSERT INTO pp_done VALUES(?,?,?)',(start,key,v.signature))
            elif task.get('status') in ('matched','verified'):
                c.execute('INSERT INTO pp_done VALUES(?,?,?)',(start,key,'skip:'+v.signature))
            audit(c,start,'Update checklist' ,dict(key=key,**v.model_dump()))
        return {'ok':True}

    @app.delete('/api/planning/period/{start}/budget')
    def remove_budget(start:str,category:str):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            period(c,start,True)
            if not c.execute('DELETE FROM pp_budget WHERE period=? AND category=?',(start,category)).rowcount:
                fail('Budget not found',404)
            audit(c,start,'Remove category budget',{'category':category})
        return {'ok':True}

    @app.put('/api/planning/period/{start}/budget')
    def budget(start:str,v:Budget):
        init();cat=v.category.strip()
        if not cat:fail('Category required')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);c.execute('INSERT OR REPLACE INTO pp_budget VALUES(?,?,?)',(start,cat,v.amount));audit(c,start,'Save biweekly budget',v.model_dump())
        return {'ok':True}
    def write_funding(c,start,p,id,v,only_unassigned=False):
        t=tx(c,id)
        if not t or not valid_card(t) or fingerprint(t)!=v.fingerprint:fail('Transaction changed or is ineligible; reload',409)
        if not (day(start)-timedelta(days=p['lookback'])<=day(t['posted'])<=min(end(start),date.today())):fail('Transaction outside period and lookback')
        old=c.execute('SELECT * FROM pp_funding WHERE tx_id=?',(id,)).fetchone()
        if old and (only_unassigned or old['period']!=start):fail('Already assigned; reload',409)
        expected={i:-x['amount'] for i,x in enumerate(tx_parts(t))};totals=defaultdict(int);keys=set()
        for a in v.parts:
            account(c,a.account,'cash');key=(a.part,a.account)
            if key in keys or a.part not in expected or not a.amount or (a.amount>0)!=(expected[a.part]>0):fail('Invalid or repeated funding allocation')
            keys.add(key);totals[a.part]+=a.amount
        if dict(totals)!=expected:fail('Each split must be fully funded to the exact cent')
        parts=[a.model_dump() for a in v.parts];c.execute('INSERT OR REPLACE INTO pp_funding VALUES(?,?,?,?)',(id,start,v.fingerprint,json.dumps(parts)));audit(c,start,'Allocate transaction',{'id':id,'before':dict(old) if old else None,'parts':parts})
    @app.put('/api/planning/period/{start}/fund/{id}')
    def fund(start:str,id:int,v:Funding):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p=period(c,start,True);write_funding(c,start,p,id,v)
        return {'ok':True}
    @app.post('/api/planning/period/{start}/bulk-fund')
    def bulk_fund(start:str,v:BulkFunding):
        init()
        if len({r.id for r in v.selected})!=len(v.selected):fail('Duplicate selections')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p=period(c,start,True);account(c,v.account,'cash')
            for row in v.selected:
                t=tx(c,row.id)
                if not t or not valid_card(t) or fingerprint(t)!=row.fingerprint:fail('Selected transaction changed or is ineligible; reload',409)
                parts=[Allocation(part=i,account=v.account,amount=-part['amount']) for i,part in enumerate(tx_parts(t))]
                write_funding(c,start,p,row.id,Funding(fingerprint=row.fingerprint,parts=parts),only_unassigned=True)
        return {'assigned':len(v.selected)}
    @app.delete('/api/planning/period/{start}/fund/{id}')
    def unfund(start:str,id:int):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);old=c.execute('SELECT * FROM pp_funding WHERE period=? AND tx_id=?',(start,id)).fetchone();c.execute('DELETE FROM pp_funding WHERE period=? AND tx_id=?',(start,id));audit(c,start,'Remove allocation',dict(old) if old else {'id':id})
        return {'ok':True}
    @app.post('/api/planning/period/{start}/discard')
    def discard(start:str,v:Close):
        init()
        if not v.confirm:fail('Explicit confirmation required')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p=period(c,start,True)
            if c.execute("SELECT 1 FROM pp_audit WHERE period=? AND action='Close period'",(start,)).fetchone():fail('Previously closed periods cannot be discarded',409)
            record={}
            for table in ('pp_done','pp_deposit','pp_route','pp_item','pp_budget','pp_funding','pp_reimbursement'):
                record[table]=rows(c,'SELECT * FROM '+table+' WHERE period=?',(start,));c.execute('DELETE FROM '+table+' WHERE period=?',(start,))
            c.execute('DELETE FROM pp_period WHERE start=?',(start,));audit(c,start,'Discard draft',{'period':p,'entries':record})
        return {'ok':True}
    @app.post('/api/planning/period/{start}/close')
    def close(start:str,v:Close):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);d=dashboard(c,start)
            if d['issues']:fail('Resolve allocation and confirmation issues before closing',409)
            if not v.confirm:fail('Explicit confirmation required')
            d['candidates']=[];d['candidate_total']=0;d['payroll_candidates']=[];c.execute("UPDATE pp_period SET closed=CURRENT_TIMESTAMP,snapshot=? WHERE start=?",(json.dumps(d,ensure_ascii=False),start));audit(c,start,'Close period',d['totals'])
        return {'ok':True}
    @app.post('/api/planning/period/{start}/reopen')
    def reopen(start:str,v:Close):
        init()
        if not v.confirm:fail('Explicit confirmation required')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p=period(c,start)
            if p['closed']:audit(c,start,'Reopen period',{'snapshot':json.loads(p['snapshot'])});c.execute('UPDATE pp_period SET closed=NULL,snapshot=NULL WHERE start=?',(start,))
        return {'ok':True}
    @app.post('/api/planning/period/{start}/reimbursement')
    def add_reimbursement(start:str,v:Reimbursement):return save_reimbursement(start,v)
    @app.put('/api/planning/period/{start}/reimbursement/{id}')
    def edit_reimbursement(start:str,id:int,v:Reimbursement):return save_reimbursement(start,v,id)
    def save_reimbursement(start,v,id=None):
        init()
        if v.received>v.expected or not v.person.strip() or not v.description.strip():fail('Invalid reimbursement amounts or description')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);account(c,v.account,'cash');args=(v.person.strip(),v.description.strip(),v.account,v.expected,v.received)
            if id is None:id=c.execute('INSERT INTO pp_reimbursement(period,person,description,account,expected,received) VALUES(?,?,?,?,?,?)',(start,*args)).lastrowid
            elif not c.execute('UPDATE pp_reimbursement SET person=?,description=?,account=?,expected=?,received=? WHERE period=? AND id=?',(*args,start,id)).rowcount:fail('Reimbursement not found',404)
            audit(c,start,'Save reimbursement',{'id':id,**v.model_dump()})
        return {'id':id}
    @app.delete('/api/planning/period/{start}/reimbursement/{id}')
    def delete_reimbursement(start:str,id:int):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');period(c,start,True);c.execute('DELETE FROM pp_reimbursement WHERE period=? AND id=?',(start,id));audit(c,start,'Remove reimbursement',{'id':id})
        return {'ok':True}
    @app.put('/api/planning/goal')
    def goal(v:Goal):
        init()
        with db() as c:account(c,v.account,'cash');c.execute('INSERT OR REPLACE INTO pp_goal VALUES(?,?,?)',(v.account,v.target,v.contribution));audit(c,None,'Savings goal',v.model_dump())
        return {'ok':True}
    @app.delete('/api/planning/goal/{id}')
    def delete_goal(id:int):
        init()
        with db() as c:c.execute('DELETE FROM pp_goal WHERE account=?',(id,));audit(c,None,'Remove goal',{'account':id})
        return {'ok':True}
    @app.put('/api/planning/debt')
    def debt(v:Debt):
        init()
        with db() as c:
            if not c.execute("SELECT 1 FROM accounts WHERE id=? AND kind IN ('credit','liability')",(v.account,)).fetchone():fail('Select a debt account')
            c.execute('INSERT OR REPLACE INTO pp_debt VALUES(?,?,?)',(v.account,v.apr_bps,v.payment));audit(c,None,'Debt plan',v.model_dump())
        return {'ok':True}
    @app.delete('/api/planning/debt/{id}')
    def delete_debt(id:int):
        init()
        with db() as c:c.execute('DELETE FROM pp_debt WHERE account=?',(id,));audit(c,None,'Remove debt plan',{'account':id})
        return {'ok':True}
