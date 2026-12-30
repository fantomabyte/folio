"""Local financial planning. All money is integer cents; estimates never move funds."""
import calendar
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Literal

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field

TRANSFER = ('internal transfer', 'internal transfers', 'credit card payment', 'savings transfer', 'savings transfers')
INCLUDED = "t.ignored='' AND lower(trim(t.category)) NOT IN (?,?,?,?,?) AND NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id)"
CADENCES = ('weekly', 'biweekly', 'monthly', 'quarterly', 'annual')
SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS fm_track(plan INTEGER PRIMARY KEY REFERENCES fm_recurring(id) ON DELETE CASCADE,
       account_id INTEGER REFERENCES accounts(id), merchant TEXT NOT NULL DEFAULT '')''',
    'CREATE TABLE IF NOT EXISTS fm_dismissed(token TEXT PRIMARY KEY)',
    'CREATE TABLE IF NOT EXISTS fm_budgets(category TEXT PRIMARY KEY, amount INTEGER NOT NULL CHECK(amount>0))',
    '''CREATE TABLE IF NOT EXISTS fm_recurring(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
       amount INTEGER NOT NULL CHECK(amount<>0), next_due TEXT NOT NULL, cadence TEXT NOT NULL,
       kind TEXT NOT NULL, forecast INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE IF NOT EXISTS fm_rules(id INTEGER PRIMARY KEY, merchant TEXT NOT NULL,
       direction TEXT NOT NULL, category TEXT NOT NULL, tags TEXT NOT NULL, ignored TEXT NOT NULL,
       enabled INTEGER NOT NULL DEFAULT 1)''',
    '''CREATE TABLE IF NOT EXISTS fm_net_worth(day TEXT PRIMARY KEY, total INTEGER NOT NULL,
       cash INTEGER NOT NULL, captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''',
)


def ensure_schema(c):
    # execute rather than executescript: never implicitly commit the Plaid transaction.
    for sql in SCHEMA:
        c.execute(sql)
    c.execute("""CREATE TABLE IF NOT EXISTS tx_identity(
        tx_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
        description TEXT NOT NULL DEFAULT '', alias TEXT NOT NULL DEFAULT '')""")
    fields={r[1] for r in c.execute('PRAGMA table_info(fm_rules)')}
    for name,kind in [('match_on',"TEXT DEFAULT 'exact'"),('account_id','INTEGER'),
                      ('minimum','INTEGER'),('maximum','INTEGER'),('alias',"TEXT DEFAULT ''")]:
        if name not in fields:
            c.execute(f'ALTER TABLE fm_rules ADD COLUMN {name} {kind}')
    if 'amount' not in {r[1] for r in c.execute('PRAGMA table_info(fm_rules)')}:
        c.execute('ALTER TABLE fm_rules ADD COLUMN amount INTEGER CHECK(amount>=0)')
    if 'note' not in {r[1] for r in c.execute('PRAGMA table_info(fm_rules)')}:
        c.execute("ALTER TABLE fm_rules ADD COLUMN note TEXT NOT NULL DEFAULT ''")
    from splits import ensure_schema as ensure_splits
    ensure_splits(c)


def month_start(s):
    try:
        if not re.fullmatch(r'\d{4}-\d{2}', s):
            raise ValueError()
        d = date.fromisoformat(s+'-01')
        if not 1901 <= d.year <= 9998:
            raise ValueError()
        return d
    except ValueError:
        raise HTTPException(422, 'Use YYYY-MM for month') from None


def shift_month(d, n):
    year, month0 = divmod(d.year*12+d.month-1+n, 12)
    month = month0+1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def occurrence(anchor, cadence, n):
    if cadence in ('weekly', 'biweekly'):
        return anchor+timedelta(days=n*(7 if cadence=='weekly' else 14))
    if cadence in ('monthly', 'quarterly', 'annual'):
        return shift_month(anchor, n*{'monthly':1,'quarterly':3,'annual':12}[cadence])
    return anchor


def schedule(anchor, cadence, start, end, skip_first=False):
    if cadence not in CADENCES:
        return [anchor] if not skip_first and start<=anchor<=end else []
    # Bounds avoid walking years of old weekly schedules.
    if cadence in ('weekly','biweekly'):
        n=max(0,(start-anchor).days//(7 if cadence=='weekly' else 14))
    else:
        months=(start.year-anchor.year)*12+start.month-anchor.month
        n=max(0,months//{'monthly':1,'quarterly':3,'annual':12}[cadence])
    if skip_first: n=max(n,1)
    out=[]
    while True:
        try: d=occurrence(anchor,cadence,n)
        except (OverflowError,ValueError): break
        if d>end: break
        if d>=start: out.append(d)
        n+=1
    return out


def dicts(c,sql,args=()):
    return [dict(r) for r in c.execute(sql,args)]


def eligible(c,start,end,*,bank_records=False):
    table,field=('transactions','posted') if bank_records else ('reporting_allocations','reporting_date')
    return dicts(c,f'''SELECT t.id,t.account_id,t.{field} AS posted,t.merchant,t.amount,t.category
        FROM {table} t WHERE {INCLUDED} AND t.{field}>=? AND t.{field}<? AND t.amount<>0''',
        (*TRANSFER,start.isoformat(),end.isoformat()))


def totals(rows):
    return {'income':sum(r['amount'] for r in rows if r['amount']>0),'expense':sum(-r['amount'] for r in rows if r['amount']<0)}


def spending(rows,key):
    grouped=defaultdict(int)
    for r in rows:
        if r['amount']<0: grouped[r[key]]-=r['amount']
    return [{'name':k,'amount':v} for k,v in sorted(grouped.items(),key=lambda x:(-x[1],x[0].casefold()))]


def recurring_candidates(rows,as_of):
    groups=defaultdict(list)
    for r in rows:
        groups[(r['account_id'],r['merchant'].strip().casefold(),r['amount']>0)].append(r)
    out=[]
    for (account,merchant,positive),rs in groups.items():
        # Same-day repeated purchases are not evidence of recurring cadence.
        rs=sorted(rs,key=lambda r:r['posted'])[-8:]
        if len(rs)<3 or not merchant: continue
        ds=[date.fromisoformat(r['posted']) for r in rs]
        gaps=[(b-a).days for a,b in zip(ds,ds[1:])]
        if not all(gaps): continue
        cadence=None
        for name,target,tol in [('weekly',7,2),('biweekly',14,3),('monthly',30,5),('quarterly',91,7),('annual',365,10)]:
            if all(abs(g-target)<=tol for g in gaps) and (as_of-ds[-1]).days<=target+tol+7:
                cadence=name;break
        if not cadence: continue
        amounts=[r['amount'] for r in rs]; estimate=int(median(amounts))
        if not estimate: continue
        stable=all(abs(v-estimate)<=max(100,abs(estimate)//10) for v in amounts)
        # Variable recurring payments are suggestions, never automatically subscriptions.
        kind='income' if positive else ('subscription candidate' if stable and cadence in ('monthly','annual') else 'expense')
        next_due=occurrence(ds[-1],cadence,1)
        out.append(dict(name=rs[-1]['merchant'],account_id=account,amount=estimate,cadence=cadence,kind=kind,stable=stable,count=len(rs),last=ds[-1].isoformat(),next_due=next_due.isoformat()))
    return sorted(out,key=lambda x:(x['next_due'],x['name']))


def capture(c,as_of=None):
    from workspace import property_summary
    as_of=as_of or date.today()
    accounts=dicts(c,'SELECT id,name,kind,balance FROM accounts')
    if not accounts: return None
    _,net=property_summary(c,accounts)
    cash=sum(a['balance'] for a in accounts if a['kind']=='cash')
    c.execute('INSERT INTO fm_net_worth(day,total,cash) VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET total=excluded.total,cash=excluded.cash,captured_at=CURRENT_TIMESTAMP',(as_of.isoformat(),net,cash))
    return {'day':as_of.isoformat(),'total':net,'cash':cash}


def shared_bill(r,bills):
    # A matching bill already supplies the calendar and cash-flow event.
    return r['amount']<0 and any(
        b['name'].strip().casefold()==r['name'].strip().casefold()
        and b['cadence']==r['cadence'] and abs(b['amount'])==-r['amount']
        and b.get('due')==r['next_due'] for b in bills)


def upcoming(c,as_of,days):
    end=as_of+timedelta(days=days)
    events=[];overdue=[]
    bills=dicts(c,'SELECT * FROM bills')
    for b in bills:
        anchor=date.fromisoformat(b['due'])
        if anchor<as_of and not b['paid']:
            overdue.append({'name':b['name'],'date':b['due'],'amount':-b['amount'],'source':'bill','forecast':True,'id':b['id']})
        for d in schedule(anchor,b['cadence'],as_of,end,skip_first=bool(b['paid'])):
            events.append({'name':b['name'],'date':d.isoformat(),'amount':-b['amount'],'source':'bill','forecast':True,'id':b['id']})
    for r in dicts(c,TRACKED):
        if shared_bill(r,bills):
            continue
        anchor=date.fromisoformat(r['next_due'])
        for d in schedule(anchor,r['cadence'],as_of,end):
            events.append({'name':r['name'],'date':d.isoformat(),'amount':r['amount'],'source':r['kind'],**({'funding':r['account_id']} if r['account_id'] else {}),'forecast':bool(r['forecast']),'id':r['id']})
    return sorted(events,key=lambda e:(e['date'],e['name'])),sorted(overdue,key=lambda e:e['date'])


def calendar_month(c,month):
    start=month_start(month); end=shift_month(start,1)-timedelta(days=1)
    events,_=upcoming(c,start,(end-start).days)
    for b in dicts(c,'SELECT * FROM bills WHERE paid=1 AND due>=? AND due<=?',(start.isoformat(),end.isoformat())):
        events.append({'name':b['name'],'date':b['due'],'amount':-b['amount'],'source':'bill','forecast':False,'id':b['id'],'paid':True})
    return {'month':month,'events':sorted(events,key=lambda e:(e['date'],e['name'],e['source'],e['id']))}


TRACKED="""SELECT r.*,p.account_id,coalesce(nullif(p.merchant,''),r.name) merchant
           FROM fm_recurring r LEFT JOIN fm_track p ON p.plan=r.id"""
PER_YEAR=dict(weekly=52,biweekly=26,monthly=12,quarterly=4,annual=1)


def recurring_overview(c,as_of):
    history=eligible(c,as_of-timedelta(days=1150),as_of+timedelta(days=1),bank_records=True)
    by_key=defaultdict(list)
    for t in history:
        by_key[(t['account_id'],t['merchant'].strip().casefold(),t['amount']>0)].append(t)
    ignored={r[0] for r in c.execute('SELECT token FROM fm_dismissed')}
    plans=dicts(c,TRACKED+' ORDER BY next_due,r.id')
    bills=dicts(c,'SELECT * FROM bills WHERE cadence IN (?,?,?,?,?)',CADENCES)
    known=set()
    for b in bills:
        known.add((None,b['name'].strip().casefold(),False))
        b.update(kind='bill',next_due=b['due'],amount=-b['amount'],forecast=True)
    annual=0
    for r in plans+bills:
        key=(r.get('account_id'),r.get('merchant',r['name']).strip().casefold(),r['amount']>0)
        known.add(key)
        anchor=date.fromisoformat(r['next_due'])
        if anchor>=as_of and not r.get('paid'):
            due=anchor
        else:
            dates=schedule(anchor,r['cadence'],as_of,date.max if anchor.year>=9998 else max(as_of,anchor)+timedelta(days=370),bool(r.get('paid')))
            due=dates[0] if dates else anchor
        r['upcoming']=due.isoformat()
        r['annual']=abs(r['amount'])*PER_YEAR[r['cadence']]
        r['in_bills']=r['kind']!='bill' and shared_bill(r,bills)
        if r['amount']<0 and not r['in_bills']:
            annual+=r['annual']
        matches=by_key.get(key,[])
        if key[0] is None:
            groups=[v for k,v in by_key.items() if k[1:]==key[1:]]
            matches=groups[0] if len(groups)==1 else []
        if matches:
            recent=sorted(matches,key=lambda t:(t['posted'],t['id']))[-6:]
            r['charges']=[dict(day=t['posted'],amount=t['amount']) for t in reversed(recent)]
            last=recent[-1]
            expected=occurrence(date.fromisoformat(last['posted']),r['cadence'],1)
            grace={'weekly':3,'biweekly':5,'monthly':7,'quarterly':10,'annual':15}[r['cadence']]
            r['inactive']=as_of>expected+timedelta(days=grace)
            if r['kind']=='subscription' and len(recent)>1 and last['amount']<recent[-2]['amount'] and last['amount']<r['amount']:
                r['increase']=recent[-2]['amount']-last['amount']
    suggested=[]
    hidden=[]
    for r in recurring_candidates(history,as_of):
        key=(r['account_id'],r['name'].strip().casefold(),r['amount']>0)
        if key in known or (None,*key[1:]) in known:
            continue
        if r['next_due']<as_of.isoformat():
            anchor=date.fromisoformat(r['last'])
            r['next_due']=schedule(anchor,r['cadence'],as_of,as_of+timedelta(days=370))[0].isoformat()
        r['token']=hashlib.sha256(json.dumps(key).encode()).hexdigest()
        r['annual']=abs(r['amount'])*PER_YEAR[r['cadence']]
        (hidden if r['token'] in ignored else suggested).append(r)
    return plans,suggested,dict(bills=bills,hidden=hidden,annual=annual)


def report(c,month,days,as_of=None):
    as_of=as_of or date.today(); start=month_start(month); end=shift_month(start,1)
    # Do not include future posted rows in spending or detection.
    rows=eligible(c,start,min(end,as_of+timedelta(days=1)))
    groups=spending(rows,'category'); previous=totals(eligible(c,shift_month(start,-1),start))
    amounts={x['name']:x['amount'] for x in groups}
    budgets=[{**b,'spent':amounts.get(b['category'],0),'remaining':b['amount']-amounts.get(b['category'],0)} for b in dicts(c,'SELECT * FROM fm_budgets ORDER BY category')]
    trend_rows=eligible(c,shift_month(start,-5),min(end,as_of+timedelta(days=1)))
    trend=[]
    for i in range(-5,1):
        m=shift_month(start,i).isoformat()[:7]
        trend.append({'month':m,**totals([r for r in trend_rows if r['posted'].startswith(m)])})
    rec,candidates,tracking=recurring_overview(c,as_of)
    events,overdue=upcoming(c,as_of,days)
    cash=c.execute("SELECT COALESCE(SUM(balance),0) FROM accounts WHERE kind='cash'").fetchone()[0]
    forecast_events=[e for e in events if e['forecast']]
    income=sum(e['amount'] for e in forecast_events if e['amount']>0)
    expense=sum(-e['amount'] for e in forecast_events if e['amount']<0)
    owed=sum(-e['amount'] for e in overdue)
    return {'month':month,'as_of':as_of.isoformat(),'days':days,'summary':totals(rows),'previous':previous,'budgets':budgets,'categories':groups,'merchants':spending(rows,'merchant')[:25],'trend':trend,'recurring':rec,'tracking':tracking,'suggestions':candidates,'events':events,'overdue':overdue,'forecast':{'cash':cash,'income':income,'expense':expense,'overdue':owed,'projected':cash+income-expense-owed},'snapshots':dicts(c,'SELECT * FROM fm_net_worth ORDER BY day DESC LIMIT 366')[::-1],'rules':dicts(c,'SELECT * FROM fm_rules ORDER BY id')}


class Budget(BaseModel):
    category:str=Field(min_length=1,max_length=200)
    amount:int=Field(ge=1,le=100000000000)


class Dismissal(BaseModel):
    token:str=Field(pattern='^[a-f0-9]{64}$')
    hidden:bool


class Recurring(BaseModel):
    account_id:int|None=Field(None,gt=0)
    merchant:str=Field('',max_length=300)
    name:str=Field(min_length=1,max_length=300)
    amount:int=Field(ge=-100000000000,le=100000000000)
    next_due:date
    cadence:Literal['weekly','biweekly','monthly','quarterly','annual']
    kind:Literal['subscription','income','expense']
    forecast:bool=False


class Rule(BaseModel):
    match_on:Literal['exact','contains','description']='exact'
    account_id:int|None=Field(None,gt=0)
    minimum:int|None=Field(None,ge=0,le=100000000000,strict=True)
    maximum:int|None=Field(None,ge=0,le=100000000000,strict=True)
    alias:str=Field('',max_length=300)
    merchant:str=Field(min_length=1,max_length=300)
    direction:Literal['any','income','expense']='any'
    category:str=Field(default='',max_length=200)
    tags:str=Field(default='',max_length=2000)
    ignored:Literal['','budget','everything']=''
    enabled:bool=True
    amount:int|None=Field(default=None,ge=0,le=100000000000,strict=True)
    note:str=Field(default='',max_length=12000)
    apply_historical:bool=False
    preview_digest:str|None=Field(default=None,max_length=64)


def clean_rule(v):
    r=v.model_dump();r['merchant']=r['merchant'].strip();r['category']=r['category'].strip()
    r['tags']=', '.join(dict.fromkeys(t.strip() for t in r['tags'].split(',') if t.strip()))
    r['note']=r['note'].strip()
    r['alias']=r['alias'].strip()
    if r['amount'] is not None and (r['minimum'] is not None or r['maximum'] is not None):
        raise HTTPException(422,'Choose an exact amount or a range')
    if r['maximum'] is not None and (r['minimum'] or 0)>r['maximum']:
        raise HTTPException(422,'Minimum exceeds maximum')
    if not r['merchant'] or not (r['alias'] or r['category'] or r['tags'] or r['ignored'] or r['note']): raise HTTPException(422,'Merchant and at least one action required')
    return r


def matches(r,t):
    text=(t['description'] if r['match_on']=='description' else t['merchant']).strip().casefold()
    term=r['merchant'].casefold()
    return ((term==text if r['match_on']=='exact' else term in text) and
            (r['account_id'] is None or t['account_id']==r['account_id']) and
            (r['minimum'] is None or abs(t['amount'])>=r['minimum']) and
            (r['maximum'] is None or abs(t['amount'])<=r['maximum']) and
            (r['amount'] is None or r['amount']==abs(t['amount'])) and
            (r['direction']=='any' or (r['direction']=='income' and t['amount']>0) or (r['direction']=='expense' and t['amount']<0)))


RULE_TX="""SELECT t.*,coalesce(i.description,'') description,coalesce(i.alias,'') alias
           FROM transactions t LEFT JOIN tx_identity i ON i.tx_id=t.id """
PRIORITY=' ORDER BY (amount IS NULL),id'


def apply_new_rule(c,txid):
    # Only new Plaid or manual records, not edits, backfill links or historical imports.
    t=c.execute(RULE_TX+'WHERE t.id=?',(txid,)).fetchone()
    if not t or t['category']!='Uncategorized' or t['note'] or t['tags'] or t['ignored']:return False
    if c.execute('SELECT 1 FROM tx_splits WHERE tx_id=?',(txid,)).fetchone():return False
    r=next((r for r in c.execute('SELECT * FROM fm_rules WHERE enabled=1'+PRIORITY) if matches(r,t)),None)
    if not r:return False
    return apply_rule(c,r,t)


def apply_rule(c,r,t):
    before={k:t[k] for k in ('category','note','ignored','tags')}
    after={**before,'category':r['category'] or before['category'],'tags':r['tags'],'ignored':r['ignored'],'note':r['note'] or before['note']}
    if r['alias']:
        before['alias']=t['alias']
        after['alias']=r['alias']
    if after==before:return False
    if r['alias']:
        set_alias(c,t['id'],r['alias'])
    c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?',(*(after[k] for k in ('category','note','ignored','tags')),t['id']))
    c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(t['id'],json.dumps(before),json.dumps(after)))
    return True


def set_alias(c,tx_id,alias):
    c.execute('INSERT INTO tx_identity(tx_id,alias) VALUES(?,?) ON CONFLICT(tx_id) DO UPDATE SET alias=excluded.alias',(tx_id,alias))


def historical_plan(c,r):
    ts=dicts(c,"""SELECT t.*, EXISTS(SELECT 1 FROM tx_splits s WHERE s.tx_id=t.id) has_split
        FROM ("""+RULE_TX+""") t WHERE NOT EXISTS (SELECT 1 FROM plaid_removed p WHERE p.tx_id=t.id) ORDER BY t.id""")
    matched=[t for t in ts if matches(r,t)]
    changed=[t for t in matched if not t['has_split'] and r['enabled'] and
             ((r['alias'] and t['alias']!=r['alias']) or t['category']!=(r['category'] or t['category']) or t['tags']!=r['tags'] or t['ignored']!=r['ignored'] or (r['note'] and t['note']!=r['note']))]
    signature={k:v for k,v in r.items() if k!='preview_digest'}
    digest=hashlib.sha256(json.dumps([signature,matched],sort_keys=True).encode()).hexdigest()
    return changed,{'historical_matches':len(matched),'historical_changes':len(changed),
                    'split_skipped':sum(t['has_split'] for t in matched),
                    'notes_replaced':sum(bool(r['note'] and t['note'] and t['note']!=r['note']) for t in changed),
                    'previously_classified':sum(bool(t['category']!='Uncategorized' or t['tags'] or t['ignored']) for t in changed),
                    'digest':digest,'examples':[{k:t[k] for k in ('merchant','amount','posted','category')} for t in changed[:8]]}


def install(app,db,init):
    @app.get('/api/finance/calendar')
    def get_calendar(month:str=Query(...,max_length=7)):
        init()
        with db() as c:
            c.execute('BEGIN')
            return calendar_month(c,month)

    @app.get('/api/finance')
    def get_finance(month:str=Query('',max_length=7),days:int=Query(30,ge=1,le=90)):
        init()
        with db() as c:
            c.execute('BEGIN')
            return report(c,month or date.today().isoformat()[:7],days)

    @app.post('/api/finance/budget')
    def save_budget(v:Budget):
        category=v.category.strip()
        if not category or category.casefold() in TRANSFER:raise HTTPException(422,'Choose a spending category')
        init()
        with db() as c:
            c.execute('INSERT INTO fm_budgets VALUES(?,?) ON CONFLICT(category) DO UPDATE SET amount=excluded.amount',(category,v.amount))
        return {'ok':True}

    @app.delete('/api/finance/budget')
    def delete_budget(category:str=Query(...,max_length=200)):
        init()
        with db() as c:c.execute('DELETE FROM fm_budgets WHERE category=?',(category,))
        return {'ok':True}

    @app.post('/api/finance/recurring-visibility')
    def recurring_visibility(v:Dismissal):
        init()
        with db() as c:
            c.execute('INSERT OR IGNORE INTO fm_dismissed VALUES(?)' if v.hidden else
                      'DELETE FROM fm_dismissed WHERE token=?',(v.token,))
        return {'ok':True}

    def put_recurring(v,id=None):
        if not v.name.strip() or not v.amount or (v.amount>0)!=(v.kind=='income') or not 1901<=v.next_due.year<=9998:
            raise HTTPException(422,'Invalid recurring payment amount, type or date')
        init()
        args=(v.name.strip(),v.amount,v.next_due.isoformat(),v.cadence,v.kind,v.forecast)
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            merchant=v.merchant.strip() or v.name.strip()
            if v.account_id:
                account=c.execute('SELECT kind FROM accounts WHERE id=?',(v.account_id,)).fetchone()
                if not account or (v.forecast and account[0]!='cash'):
                    raise HTTPException(422,'Only cash accounts can fund a forecast directly.')
            if c.execute('''SELECT 1 FROM fm_recurring r LEFT JOIN fm_track p ON p.plan=r.id
                    WHERE r.id<>? AND coalesce(p.account_id,0)=? AND lower(trim(r.name))=lower(?)
                    AND r.cadence=? AND r.amount=? AND r.next_due=?''',
                    (id or 0,v.account_id or 0,v.name.strip(),v.cadence,v.amount,v.next_due.isoformat())).fetchone():
                raise HTTPException(409,'This schedule already exists. Edit it instead.')
            if v.forecast and v.amount<0 and c.execute(
                    'SELECT 1 FROM bills WHERE lower(trim(name)) IN (lower(?),lower(?)) AND cadence=?',
                    (v.name.strip(),merchant,v.cadence)).fetchone():
                raise HTTPException(409,'Already in the bill calendar. Turn off forecast inclusion here.')
            if id is None:
                id=c.execute('INSERT INTO fm_recurring(name,amount,next_due,cadence,kind,forecast) VALUES(?,?,?,?,?,?)',args).lastrowid
            elif not c.execute('UPDATE fm_recurring SET name=?,amount=?,next_due=?,cadence=?,kind=?,forecast=? WHERE id=?',(*args,id)).rowcount:
                raise HTTPException(404,'Recurring plan not found')
            c.execute('INSERT OR REPLACE INTO fm_track(plan,account_id,merchant) VALUES(?,?,?)',(id,v.account_id,merchant))
        return {'id':id,'ok':True}

    @app.post('/api/finance/recurring')
    def new_recurring(v:Recurring):return put_recurring(v)
    @app.patch('/api/finance/recurring/{id}')
    def edit_recurring(id:int,v:Recurring):return put_recurring(v,id)
    @app.delete('/api/finance/recurring/{id}')
    def delete_recurring(id:int):
        init()
        with db() as c:c.execute('DELETE FROM fm_recurring WHERE id=?',(id,))
        return {'ok':True}

    @app.post('/api/finance/rule/preview')
    def preview_rule(v:Rule):
        r=clean_rule(v);init()
        with db() as c:
            if r['apply_historical']:
                return historical_plan(c,r)[1]
            ts=dicts(c,RULE_TX+"WHERE t.category='Uncategorized' AND t.note='' AND t.tags='' AND t.ignored='' AND NOT EXISTS (SELECT 1 FROM plaid_removed p WHERE p.tx_id=t.id) AND NOT EXISTS (SELECT 1 FROM tx_splits s WHERE s.tx_id=t.id)")
        return {'historical_matches':sum(matches(r,t) for t in ts),'historical_changes':0}

    def put_rule(v,id=None):
        r=clean_rule(v);init();args=tuple(r[k] for k in ('merchant','direction','category','tags','ignored','enabled','amount','note','account_id','match_on','minimum','maximum','alias'))
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if r['account_id'] and not c.execute('SELECT 1 FROM accounts WHERE id=?',(r['account_id'],)).fetchone():
                raise HTTPException(422,'Unknown account')
            changed=[]
            if r['apply_historical']:
                if not r['enabled']:raise HTTPException(422,'Enable the rule before applying it to history')
                changed,preview=historical_plan(c,r)
                if not r['preview_digest'] or r['preview_digest']!=preview['digest']:
                    raise HTTPException(409,'Historical matches changed or were not previewed. Preview again before saving.')
            if id is None:
                id=c.execute('INSERT INTO fm_rules(merchant,direction,category,tags,ignored,enabled,amount,note,account_id,match_on,minimum,maximum,alias) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',args).lastrowid
            elif not c.execute('UPDATE fm_rules SET merchant=?,direction=?,category=?,tags=?,ignored=?,enabled=?,amount=?,note=?,account_id=?,match_on=?,minimum=?,maximum=?,alias=? WHERE id=?',(*args,id)).rowcount:
                raise HTTPException(404,'Rule not found')
            count=sum(apply_rule(c,r,t) for t in changed)
        return {'id':id,'ok':True,'historical_changes':count}

    @app.post('/api/finance/rule')
    def new_rule(v:Rule):return put_rule(v)
    @app.patch('/api/finance/rule/{id}')
    def edit_rule(id:int,v:Rule):return put_rule(v,id)
    @app.delete('/api/finance/rule/{id}')
    def delete_rule(id:int):
        init()
        with db() as c:c.execute('DELETE FROM fm_rules WHERE id=?',(id,))
        return {'ok':True}

    @app.post('/api/finance/snapshot')
    def snapshot():
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return {'snapshot':capture(c)}
