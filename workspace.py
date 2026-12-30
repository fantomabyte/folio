"""Bounded UI queries and private workspace preferences; no external network calls."""
import json
import hashlib
import uuid
from datetime import date, timedelta
from typing import Literal
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
import amazon_orders
import splits

VISIBLE = 'NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id)'
JOIN = ' FROM register_transactions t JOIN accounts a ON a.id=t.account_id WHERE '+VISIBLE
COLS = """SELECT t.*,a.name account_name,
 (SELECT alias FROM tx_identity WHERE tx_id=t.id) display_name,
 (SELECT s.suffix FROM plaid_card_suffix s WHERE s.external_key=t.external_key) card_suffix,
 (SELECT l.order_id FROM amazon_order_links l WHERE l.tx_id=t.id) amazon_order_id,
 EXISTS(SELECT 1 FROM amazon_order_links l WHERE l.tx_id=t.id AND
 (l.account_id<>t.account_id OR l.posted<>t.posted OR l.amount<>t.amount OR l.merchant<>t.merchant)) amazon_order_stale"""
SIZES = (10,25,50,100)
# The register transfer toggle covers internal and savings transfers, not credit card payments.
REGISTER_TRANSFERS = ('internal transfer','internal transfers','savings transfer','savings transfers')
SORT_COLUMNS = {'date':'t.reporting_date','merchant':'t.merchant COLLATE NOCASE',
                'account':'a.name COLLATE NOCASE','category':"(SELECT group_concat(e.category, ', ') FROM effective_transactions e WHERE e.id=t.id) COLLATE NOCASE",
                'excluded':"(SELECT CASE WHEN count(DISTINCT e.ignored)>1 THEN 'mixed' ELSE min(e.ignored) END FROM effective_transactions e WHERE e.id=t.id) COLLATE NOCASE",
                'tags':"(SELECT group_concat(e.tags, ', ') FROM effective_transactions e WHERE e.id=t.id) COLLATE NOCASE",
                'notes':'t.note COLLATE NOCASE','order':'amazon_order_id COLLATE NOCASE',
                'amount':'t.amount'}
PROTECTED_CATEGORIES = {'uncategorized','internal transfer','internal transfers',
                        'credit card payment','savings transfer','savings transfers'}
DEFAULT_CATEGORIES = ('Uncategorized','Income','Groceries','Dining & Drinks','Shopping','Auto & Transport','Bills & Utilities','Entertainment','Housing','Gifts','Health & Fitness','Travel','Internal Transfers','Credit Card Payment','Savings Transfer')

class LabelName(BaseModel):
    kind: Literal["category", "tag"]
    name: str = Field(min_length=1,max_length=200)

class Label(LabelName):
    color: str = Field(pattern=r'^#[0-9a-fA-F]{6}$')

class Property(BaseModel):
    address: str = Field(default='',max_length=300)
    value: int = Field(ge=0,le=100000000000)
    as_of: date
    mortgage_id: int | None = None
    asset_id: int | None = None
    source: str = Field(default='Manual estimate',max_length=80)


def get_meta(c,key,default):
    r=c.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
    return json.loads(r[0]) if r else default


def set_meta(c,key,value):
    c.execute('INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,json.dumps(value,ensure_ascii=False)))


def tags_of(s):
    return [v.strip() for v in (s or '').split(',') if v.strip()]


def catalog(c):
    cats=set(DEFAULT_CATEGORIES)
    tags=set()
    for r in c.execute('SELECT DISTINCT category,tags FROM effective_transactions t WHERE '+VISIBLE):
        if r[0]: cats.add(r[0])
        tags.update(tags_of(r[1]))
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rm_sources'").fetchone():
        for r in c.execute("SELECT DISTINCT json_extract(source_json,'$.category'),json_extract(source_json,'$.tags') FROM rm_sources"):
            if r[0]: cats.add(r[0])
            tags.update(tags_of(r[1]))
    prefs=get_meta(c,'label_colors',{'category':{},'tag':{}})
    archived=get_meta(c,'label_archived',{'category':[],'tag':[]})
    order=lambda names: sorted(names,key=lambda n:(n.casefold(),n))
    hidden={kind:set(archived[kind]) for kind in ('category','tag')}
    return {'categories':order((cats|set(prefs['category']))-hidden['category']),
            'tags':order((tags|set(prefs['tag']))-hidden['tag']), 'colors':prefs,
            'archived':{kind:order(names) for kind,names in hidden.items()}}


def label_name(v):
    name=v.name.strip()
    if not name or (v.kind=='tag' and ',' in name): raise HTTPException(422,'Invalid label')
    return name


def property_summary(c,accounts):
    prop=get_meta(c,'home_property',None)
    total=sum(a['balance'] for a in accounts)
    if not prop: return None,total
    indexed={a['id']:a for a in accounts}
    asset=indexed.get(prop.get('asset_id'))
    loan=indexed.get(prop.get('mortgage_id'))
    # Replace the existing asset's contribution, never add the same asset twice.
    replaced=asset['balance'] if asset and asset['kind']=='asset' else 0
    debt=loan['balance'] if loan and loan['kind']=='liability' else None
    prop={**prop,'mortgage_balance':debt,'equity':prop['value']+debt if debt is not None else None}
    return prop,total-replaced+prop['value']


OVERVIEW_PERIODS = ('current_month','last_month','last_3_months','last_6_months','last_year','current_year')


def overview_bounds(period, as_of=None):
    from finance import shift_month
    as_of = as_of or date.today()
    month = as_of.replace(day=1)
    tomorrow = as_of + timedelta(days=1)
    if period == 'current_month': return month, tomorrow
    if period == 'current_year': return as_of.replace(month=1,day=1), tomorrow
    if period == 'last_year': return date(as_of.year-1,1,1), date(as_of.year,1,1)
    n = {'last_month':1,'last_3_months':3,'last_6_months':6}[period]
    return shift_month(month,-n), month


OVERVIEW_INCLUDED = VISIBLE+" AND t.reporting_date>=? AND t.reporting_date<? AND t.ignored='' AND lower(trim(t.category)) NOT IN ('internal transfer','internal transfers','credit card payment','savings transfer','savings transfers')"

PENDING = VISIBLE+" AND t.reporting_date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM tx_review WHERE tx_id=t.id)"


class Decision(BaseModel):
    version:str=Field(min_length=1,max_length=64)
    undo:bool=False


from collections import defaultdict
from statistics import median
from finance import shift_month, matches, PRIORITY


def review_signals(c,start,end):
    # Compare posted charges only to earlier observations on the same account.
    seen=defaultdict(list)
    # A reporting date override can move a bank posting outside the selected period.
    lo,hi=c.execute('SELECT min(posted),max(posted) FROM register_transactions t WHERE '+VISIBLE+
                    ' AND t.reporting_date BETWEEN ? AND ?',(start.isoformat(),end.isoformat())).fetchone()
    if not lo:
        return {}
    start,end=date.fromisoformat(lo),date.fromisoformat(hi)
    result={}
    for row in c.execute("""SELECT t.id,t.merchant,t.account_id,t.posted,t.amount
            FROM register_transactions t WHERE """+VISIBLE+"""
            AND t.posted BETWEEN ? AND ? ORDER BY t.posted,t.id""",
            ((start-timedelta(days=180)).isoformat(),end.isoformat())):
        key=(row['account_id'],row['merchant'].strip().casefold(),row['amount']>0)
        prior=seen[key]
        amount=abs(row['amount'])
        day=date.fromisoformat(row['posted'])
        if day>=start:
            recent=[v for d,v in prior if (day-d).days<=180]
            if any(v==amount and (day-d).days<=1 for d,v in prior[-30:]):
                result[row['id']]=('duplicate',amount)
            elif len(recent)>=2 and amount>recent[-1]==recent[-2] and all(
                    26<=(a-b).days<=35 for a,b in [(day,prior[-1][0]),(prior[-1][0],prior[-2][0])]) and row['amount']<0:
                result[row['id']]=('increase',recent[-1])
            elif len(recent)>=3 and row['amount']<0:
                typical=round(median(recent))
                result[row['id']]=('high' if amount>=max(typical*2,typical+2000) else 'usual',typical)
        prior.append((day,amount))
        del prior[:-60]
    return result


def merchant_detail(c,tx_id,rows):
    item=c.execute('SELECT merchant FROM transactions t WHERE t.id=? AND '+VISIBLE,(tx_id,)).fetchone()
    if not item:
        raise HTTPException(404,'Merchant unavailable')
    name=item[0]
    today=date.today()
    months={shift_month(today.replace(day=1),n).isoformat()[:7]:0 for n in range(-5,1)}
    year=count=0
    for day,total in c.execute("""SELECT t.reporting_date,-sum(t.amount) FROM reporting_allocations t
        WHERE """+OVERVIEW_INCLUDED+""" AND t.merchant=? COLLATE NOCASE AND t.amount<0 GROUP BY t.id""",
        (min(today.replace(month=1,day=1).isoformat(),min(months)+'-01'),(today+timedelta(days=1)).isoformat(),name)):
        if day[:7] in months:
            months[day[:7]]+=total
        if day[:4]==str(today.year):
            year+=total
            count+=1
    history=rows(c,"""SELECT t.id,t.reporting_date day,t.posted,t.amount,t.category,t.account_id,
        coalesce(i.description,'') description,coalesce(i.alias,'') alias,a.name account,
        EXISTS(SELECT 1 FROM tx_splits s WHERE s.tx_id=t.id) split
        FROM register_transactions t JOIN accounts a ON a.id=t.account_id LEFT JOIN tx_identity i ON i.tx_id=t.id
        WHERE """+VISIBLE+""" AND t.merchant=? COLLATE NOCASE ORDER BY day DESC,t.id DESC""",(name,))
    rules=[dict(r) for r in c.execute('SELECT * FROM fm_rules'+PRIORITY)
           if (r['match_on']=='exact' and r['merchant'].casefold()==name.strip().casefold())
           or any(matches(r,dict(t,merchant=name)) for t in history)]
    default=next((r['category'] for r in rules if r['enabled'] and r['match_on']=='exact'
        and r['direction']=='any' and all(r[k] is None for k in ('account_id','amount','minimum','maximum'))),None)
    for t in history:
        del t['description']
    return dict(name=name,months=months,year=year,average=round(year/count) if count else 0,
                history=history,rules=rules,default=default)


def install(app,db,init,rows,modes):
    amazon_orders.install(app,db,init)
    @app.get('/api/workspace')
    def workspace(period:Literal['current_month','last_month','last_3_months','last_6_months','last_year','current_year']='current_month'):
        init()
        with db() as c:
            amazon_orders.ensure_schema(c)
            accounts=rows(c,'SELECT a.*,d.subtype AS deposit_type FROM accounts a LEFT JOIN folio_deposit_types d ON d.account_id=a.id ORDER BY a.id')
            prop,net=property_summary(c,accounts)
            start,end=overview_bounds(period)
            bounds=(start.isoformat(),end.isoformat())
            groups=rows(c,"SELECT t.category, SUM(CASE WHEN t.amount>0 THEN t.amount ELSE 0 END) income, SUM(CASE WHEN t.amount<0 THEN -t.amount ELSE 0 END) expense FROM reporting_allocations t WHERE "+OVERVIEW_INCLUDED+" GROUP BY t.category",bounds)
            daily=c.execute("SELECT t.reporting_date,-sum(t.amount) FROM reporting_allocations t WHERE "+OVERVIEW_INCLUDED+" AND t.amount<0 GROUP BY t.reporting_date ORDER BY t.reporting_date",bounds)
            summary={'daily':[[r[0],r[1]] for r in daily],'income':sum(r['income'] for r in groups),'expense':sum(r['expense'] for r in groups),'categories':sorted([[r['category'],r['expense']] for r in groups if r['expense']],key=lambda r:-r[1]),'uncategorized':c.execute('SELECT COUNT(DISTINCT t.id) FROM reporting_allocations t WHERE '+VISIBLE+" AND t.category='Uncategorized' AND t.reporting_date>=? AND t.reporting_date<?",bounds).fetchone()[0],'net_worth':net,'period':period,'start':bounds[0],'end':(end-timedelta(days=1)).isoformat()}
            summary['pending']=c.execute('SELECT count(*) FROM register_transactions t WHERE '+PENDING,
                                         (summary['start'],summary['end'])).fetchone()[0]
            return {**modes(),'accounts':accounts,'transactions':splits.attach(c,rows(c,COLS+JOIN+' AND t.reporting_date>=? AND t.reporting_date<? ORDER BY t.reporting_date DESC,t.id DESC LIMIT 5',bounds)),'bills':rows(c,'SELECT * FROM bills ORDER BY due'),'audit':rows(c,'SELECT id,tx_id,changed_at FROM audit ORDER BY id DESC LIMIT 50'),'summary':summary,'labels':catalog(c),'property':prop}

    @app.get('/api/merchant/{tx_id}')
    def merchant(tx_id:int):
        init()
        with db() as c:
            return merchant_detail(c,tx_id,rows)

    def review_card(c,tx_id,allow_reviewed=False):
        amazon_orders.ensure_schema(c)
        items=rows(c,COLS+JOIN+" AND t.id=?"+("" if allow_reviewed else " AND NOT EXISTS (SELECT 1 FROM tx_review WHERE tx_id=t.id)"),(tx_id,))
        if not items:
            raise HTTPException(409,'This transaction is no longer in the queue. Reload to continue.')
        card=splits.attach(c,items)[0]
        card['version']=hashlib.sha256(json.dumps(card,sort_keys=True).encode()).hexdigest()
        if allow_reviewed:
            card['reviewed']=bool(c.execute('SELECT 1 FROM tx_review WHERE tx_id=?',(tx_id,)).fetchone())
        return card

    @app.get('/api/review')
    def queue(start:date,end:date,mode:Literal['legacy','attention','unreviewed','all']='legacy'):
        init()
        with db() as c:
            if mode!='legacy':
                signals=review_signals(c,start,end)
                result=[]
                where=VISIBLE+" AND t.reporting_date BETWEEN ? AND ?" if mode=='all' else PENDING
                for i,uncat in c.execute("""SELECT t.id,EXISTS(SELECT 1 FROM effective_transactions e
                    WHERE e.id=t.id AND e.category='Uncategorized') AS missing
                    FROM register_transactions t WHERE """+where+" ORDER BY missing DESC,t.reporting_date DESC,t.id DESC",
                    (start.isoformat(),end.isoformat())):
                    kind,value=signals.get(i,('',0))
                    if mode!='attention' or uncat or kind in ('high','duplicate','increase'):
                        result.append(dict(id=i,kind=kind,value=value))
                return result
            # Only send IDs for the queue. Load full edit data one card at a time.
            ids=c.execute("""SELECT t.id FROM register_transactions t WHERE """+PENDING+"""
              ORDER BY EXISTS(SELECT 1 FROM effective_transactions e WHERE e.id=t.id AND e.category='Uncategorized') DESC,
              t.reporting_date DESC,t.id DESC""",(start.isoformat(),end.isoformat()))
            return [r[0] for r in ids]

    @app.get('/api/review/{tx_id}')
    def get_card(tx_id:int,include_reviewed:bool=False):
        init()
        with db() as c:
            return review_card(c,tx_id,include_reviewed)

    @app.post('/api/review/{tx_id}')
    def decide(tx_id:int,decision:Decision):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if decision.undo:
                if not c.execute('DELETE FROM tx_review WHERE tx_id=? AND receipt=?',(tx_id,decision.version)).rowcount:
                    raise HTTPException(409,'Review changed. Reload to continue.')
                return {'reviewed':False}
            if review_card(c,tx_id)['version']!=decision.version:
                raise HTTPException(409,'Transaction changed. Reload to review the latest details.')
            receipt=uuid.uuid4().hex
            c.execute('INSERT INTO tx_review(tx_id,receipt) VALUES(?,?)',(tx_id,receipt))
            return {'reviewed':True,'receipt':receipt}

    @app.get('/api/workspace/watch')
    def watch(as_of:date):
        if as_of<date(1,2,1) or as_of==date.max:raise HTTPException(422,"Invalid month")
        from finance import shift_month
        init()
        start=as_of.replace(day=1)
        prior=shift_month(start,-1)
        previous_end=min(start,prior+timedelta(days=as_of.day))
        with db() as c:
            # Compare identical elapsed days, capped at the prior month's end.
            return rows(c,"""WITH spending AS (
                SELECT t.merchant,t.category,
                    CASE WHEN t.reporting_date>=? THEN -t.amount ELSE 0 END current,
                    CASE WHEN t.reporting_date<? THEN -t.amount ELSE 0 END previous
                FROM reporting_allocations t WHERE """+OVERVIEW_INCLUDED+""" AND t.amount<0)
                SELECT 'category' kind,category name,sum(current) total,sum(previous) prior FROM spending GROUP BY category
                UNION ALL
                SELECT 'merchant',merchant,sum(current),sum(previous) FROM spending GROUP BY merchant
                ORDER BY total DESC,name""",(start.isoformat(),previous_end.isoformat(),prior.isoformat(),(as_of+timedelta(days=1)).isoformat()))

    @app.get('/api/workspace/merchants')
    def merchants(q:str=''):
        init()
        with db() as c:
            return [r[0] for r in c.execute("SELECT merchant FROM register_transactions t WHERE "+VISIBLE+
                " AND amount<0 AND instr(lower(merchant),lower(?)) GROUP BY merchant ORDER BY max(reporting_date) DESC,merchant LIMIT 50",(q,))]

    @app.get('/api/workspace/breakdown')
    def breakdown(metric:Literal['income','expense'],start:date,end:date,offset:int=Query(0,ge=0),merchant:str|None=None,category:str|None=None):
        if end<start or end==date.max:raise HTTPException(422,'Invalid date range')
        init()
        sign=' AND t.amount>0' if metric=='income' else ' AND t.amount<0'
        args=[start.isoformat(),(end+timedelta(days=1)).isoformat()]
        for field,value in [('merchant',merchant),('category',category)]:
            if value is not None:
                sign+=' AND t.'+field+'=?'
                args.append(value)
        with db() as c:
            entries=rows(c,"""SELECT t.reporting_date,t.merchant,t.category,t.amount,a.name AS account
                FROM reporting_allocations t JOIN accounts a ON a.id=t.account_id WHERE """+
                OVERVIEW_INCLUDED+sign+" ORDER BY t.reporting_date DESC,t.id DESC,t.category,t.amount LIMIT 26 OFFSET ?",
                (*args,offset))
        return {'entries':entries[:25],'more':len(entries)>25}

    @app.get('/api/transactions/page')
    def transaction_page(page:int=Query(1,ge=1),size:int=25,q:str=Query('',max_length=300),category:str=Query('',max_length=300),excluded:str='all',
                         account_id:int|None=Query(None,ge=1),sort:Literal['date','merchant','account','category','excluded','tags','notes','order','amount']='date',
                         direction:Literal['asc','desc']='desc',transfers:bool=False,
                         start:date|None=None,end:date|None=None,spending:bool=False):
        if size not in SIZES or excluded not in ('all','','budget','everything'): raise HTTPException(422,'Invalid page size or exclusion')
        if start and end and start>end: raise HTTPException(422,'Start date must not follow end date')
        init()
        sql=JOIN
        args=[]
        if q:
            sql+=' AND ('+' OR '.join('instr(lower('+col+'),lower(?))>0' for col in ('t.merchant','a.name','t.note','t.tags','t.category',
                "(SELECT alias FROM tx_identity WHERE tx_id=t.id)",
                "coalesce((SELECT l.order_id FROM amazon_order_links l WHERE l.tx_id=t.id),'')"))+' OR EXISTS (SELECT 1 FROM effective_transactions e WHERE e.id=t.id AND (instr(lower(e.category),lower(?))>0 OR instr(lower(e.tags),lower(?))>0 OR instr(lower(e.note),lower(?))>0)))'
            args.extend([q]*10)
        if account_id is not None: sql+=' AND t.account_id=?'; args.append(account_id)
        if not transfers:
            sql+=" AND EXISTS (SELECT 1 FROM effective_transactions e WHERE e.id=t.id AND lower(trim(e.category)) NOT IN (?,?,?,?))"
            args.extend(REGISTER_TRANSFERS)
        if start: sql+=' AND t.reporting_date>=?'; args.append(start.isoformat())
        if end: sql+=' AND t.reporting_date<=?'; args.append(end.isoformat())
        # All conditions must apply to the same allocation, not different parts of a split.
        part=[]
        if category: part.append('e.category=?'); args.append(category)
        if excluded!='all': part.append('e.ignored=?'); args.append(excluded)
        if spending:
            part.append("e.amount<0 AND e.ignored='' AND lower(trim(e.category)) NOT IN ('internal transfer','internal transfers','credit card payment','savings transfer','savings transfers')")
        if part: sql+=' AND EXISTS (SELECT 1 FROM effective_transactions e WHERE e.id=t.id AND '+' AND '.join(part)+')'
        with db() as c:
            amazon_orders.ensure_schema(c)
            c.execute('BEGIN')
            total=c.execute('SELECT COUNT(*)'+sql,args).fetchone()[0]
            pages=max(1,(total+size-1)//size)
            page=min(page,pages)
            order=direction.upper()
            return {'transactions':splits.attach(c,rows(c,COLS+sql+f' ORDER BY {SORT_COLUMNS[sort]} {order},t.id {order} LIMIT ? OFFSET ?',(*args,size,(page-1)*size))),'total':total,'page':page,'pages':pages,'size':size}

    @app.post('/api/labels')
    def label(v:Label):
        name=label_name(v)
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            prefs=get_meta(c,'label_colors',{'category':{},'tag':{}})
            prefs[v.kind][name]=v.color.lower()
            set_meta(c,'label_colors',prefs)
            archived=get_meta(c,'label_archived',{'category':[],'tag':[]})
            archived[v.kind]=[n for n in archived[v.kind] if n!=name]
            set_meta(c,'label_archived',archived)
        return {'ok':True}

    @app.post('/api/labels/archive')
    def archive_label(v:LabelName):
        name=label_name(v)
        if v.kind=='category' and name.casefold() in PROTECTED_CATEGORIES:
            raise HTTPException(422,'System categories cannot be removed')
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            labels=catalog(c)
            if name not in labels['categories' if v.kind=='category' else 'tags'] and name not in labels['archived'][v.kind]:
                raise HTTPException(404,'Label not found')
            archived=get_meta(c,'label_archived',{'category':[],'tag':[]})
            if name not in archived[v.kind]: archived[v.kind].append(name)
            set_meta(c,'label_archived',archived)
        return {'ok':True}

    @app.post('/api/property')
    def property_save(v:Property):
        if v.as_of>date.today() or v.source not in ('Manual estimate','Zillow (manually entered)','Appraisal','Tax assessment'): raise HTTPException(422,'Invalid valuation date or source')
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for aid,kind in ((v.mortgage_id,'liability'),(v.asset_id,'asset')):
                if aid is not None and not c.execute('SELECT 1 FROM accounts WHERE id=? AND kind=?',(aid,kind)).fetchone(): raise HTTPException(422,'Invalid linked account')
            set_meta(c,'home_property',v.model_dump(mode='json'))
        return {'ok':True}

    @app.delete('/api/property')
    def property_clear():
        init()
        with db() as c: c.execute("DELETE FROM meta WHERE key='home_property'")
        return {'ok':True}
