"""Bounded UI queries and private workspace preferences; no external network calls."""
import json
from datetime import date
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
import amazon_orders

VISIBLE = 'NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id)'
JOIN = ' FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE '+VISIBLE
COLS = """SELECT t.*,a.name account_name,
 (SELECT l.order_id FROM amazon_order_links l WHERE l.tx_id=t.id) amazon_order_id,
 EXISTS(SELECT 1 FROM amazon_order_links l WHERE l.tx_id=t.id AND
 (l.account_id<>t.account_id OR l.posted<>t.posted OR l.amount<>t.amount OR l.merchant<>t.merchant)) amazon_order_stale"""
SIZES = (10,25,50,100)
DEFAULT_CATEGORIES = ('Uncategorized','Income','Groceries','Dining & Drinks','Shopping','Auto & Transport','Bills & Utilities','Entertainment','Housing','Gifts','Health & Fitness','Travel','Internal Transfers','Credit Card Payment','Savings Transfer')

class Label(BaseModel):
    kind: str
    name: str = Field(min_length=1,max_length=200)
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
    for r in c.execute('SELECT DISTINCT category,tags FROM transactions t WHERE '+VISIBLE):
        if r[0]: cats.add(r[0])
        tags.update(tags_of(r[1]))
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rm_sources'").fetchone():
        for r in c.execute("SELECT DISTINCT json_extract(source_json,'$.category'),json_extract(source_json,'$.tags') FROM rm_sources"):
            if r[0]: cats.add(r[0])
            tags.update(tags_of(r[1]))
    prefs=get_meta(c,'label_colors',{'category':{},'tag':{}})
    return {'categories':sorted(cats|set(prefs['category']),key=str.casefold),'tags':sorted(tags|set(prefs['tag']),key=str.casefold),'colors':prefs}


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


def install(app,db,init,rows,modes):
    amazon_orders.install(app,db,init)
    @app.get('/api/workspace')
    def workspace():
        init()
        with db() as c:
            amazon_orders.ensure_schema(c)
            accounts=rows(c,'SELECT * FROM accounts ORDER BY id')
            prop,net=property_summary(c,accounts)
            month=date.today().isoformat()[:7]+'%'
            groups=rows(c,"SELECT t.category, SUM(CASE WHEN t.amount>0 THEN t.amount ELSE 0 END) income, SUM(CASE WHEN t.amount<0 THEN -t.amount ELSE 0 END) expense"+JOIN+" AND t.posted LIKE ? AND t.ignored='' AND t.category NOT IN ('Internal Transfers','Credit Card Payment','Savings Transfer') GROUP BY t.category",(month,))
            summary={'income':sum(r['income'] for r in groups),'expense':sum(r['expense'] for r in groups),'categories':sorted([[r['category'],r['expense']] for r in groups if r['expense']],key=lambda r:-r[1]),'uncategorized':c.execute('SELECT COUNT(*)'+JOIN+" AND t.category='Uncategorized'").fetchone()[0],'net_worth':net}
            return {**modes(),'accounts':accounts,'transactions':rows(c,COLS+JOIN+' ORDER BY t.posted DESC,t.id DESC LIMIT 5'),'bills':rows(c,'SELECT * FROM bills ORDER BY due'),'audit':rows(c,'SELECT id,tx_id,changed_at FROM audit ORDER BY id DESC LIMIT 50'),'summary':summary,'labels':catalog(c),'property':prop}

    @app.get('/api/transactions/page')
    def transaction_page(page:int=Query(1,ge=1),size:int=25,q:str=Query('',max_length=300),category:str=Query('',max_length=300),excluded:str='all'):
        if size not in SIZES or excluded not in ('all','','budget','everything'): raise HTTPException(422,'Invalid page size or exclusion')
        init()
        sql=JOIN
        args=[]
        if q:
            sql+=' AND ('+' OR '.join('instr(lower('+col+'),lower(?))>0' for col in ('t.merchant','a.name','t.note','t.tags','t.category',
                "coalesce((SELECT l.order_id FROM amazon_order_links l WHERE l.tx_id=t.id),'')"))+')'
            args.extend([q]*6)
        if category: sql+=' AND t.category=?'; args.append(category)
        if excluded!='all': sql+=' AND t.ignored=?'; args.append(excluded)
        with db() as c:
            amazon_orders.ensure_schema(c)
            c.execute('BEGIN')
            total=c.execute('SELECT COUNT(*)'+sql,args).fetchone()[0]
            pages=max(1,(total+size-1)//size)
            page=min(page,pages)
            return {'transactions':rows(c,COLS+sql+' ORDER BY t.posted DESC,t.id DESC LIMIT ? OFFSET ?',(*args,size,(page-1)*size)),'total':total,'page':page,'pages':pages,'size':size}

    @app.post('/api/labels')
    def label(v:Label):
        name=v.name.strip()
        if v.kind not in ('category','tag') or not name or (v.kind=='tag' and ',' in name): raise HTTPException(422,'Invalid label')
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            prefs=get_meta(c,'label_colors',{'category':{},'tag':{}})
            prefs[v.kind][name]=v.color.lower()
            set_meta(c,'label_colors',prefs)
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
