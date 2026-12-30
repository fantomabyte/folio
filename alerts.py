"""Local, current conditions. Only preferences and acknowledgement keys persist."""
from datetime import date, timedelta
import hashlib
import json
from typing import Literal
from pydantic import BaseModel, Field
from fastapi import HTTPException
import cashflow
import finance
import workspace

Kind = Literal['balance','bill','price','duplicate','budget','connection','paycheck']


class Settings(BaseModel):
    muted: list[Kind] = Field(default_factory=list)
    lead: Literal[1, 3, 7] = 3
    threshold: Literal[75, 80, 90, 100] = 80
    horizon: Literal[7, 14, 30, 60] = 14


class Action(BaseModel):
    action: Literal['read','dismiss','restore']
    keys: list[str] = Field(min_length=1,max_length=5000)


def ensure(c):
    c.execute('CREATE TABLE IF NOT EXISTS alert_preferences(id INTEGER PRIMARY KEY, settings TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS alert_state(token TEXT PRIMARY KEY, status TEXT NOT NULL)')


def build(c, today):
    row=c.execute('SELECT settings FROM alert_preferences WHERE id=1').fetchone()
    prefs=Settings.model_validate_json(row[0]) if row else Settings()
    states=dict(c.execute('SELECT token,status FROM alert_state'))
    items=[]
    def add(kind,identity,priority,**fields):
        if kind in prefs.muted:
            return
        token=hashlib.sha256(json.dumps([kind,identity]).encode()).hexdigest()
        items.append(dict(kind=kind,key=token,status=states.get(token,'new'),priority=priority,**fields))

    for item,name in c.execute("""SELECT i.item_id,i.institution
            FROM plaid_items i JOIN plaid_sync_status s USING(item_id)
            WHERE coalesce(s.error_code,'')<>'' AND (s.error_code<>'SYNC_INTERRUPTED' OR s.attempted_at<datetime('now','-10 minutes'))"""):
        add('connection',item,0,name=name)

    if not {'balance','bill'}.issubset(prefs.muted):
        flow=cashflow.build(c,today)
        limit=(today+timedelta(days=prefs.horizon)).isoformat()
        for a in flow['accounts']:
            balance=a['balance']
            breach=today.isoformat() if balance<a['minimum'] else None
            low=balance
            for e in flow['events']:
                if e['account']==a['id'] and e['date']<limit:
                    balance+=e['amount']
                    low=min(low,balance)
                    if breach is None and balance<a['minimum']:
                        breach=e['date']
            if breach:
                add('balance',[a['id'],a['minimum'],low],0,name=a['name'],account=a['id'],
                    day=breach,amount=low,minimum=a['minimum'])
        for e in flow['upcoming']:
            delta=(date.fromisoformat(e['date'])-today).days
            if not 0<=delta<=prefs.lead or e.get('possible') or e['amount']>=0:
                continue
            add('bill',[e['source'],e.get('id'),e['name'],e['date'],e['amount'],e.get('account')],1,
                name=e['name'],amount=-e['amount'],day=e['date'],source=e['source'],days=delta)

    if 'price' not in prefs.muted:
        plans,_,_=finance.recurring_overview(c,today)
        for r in plans:
            if r.get('increase') and not r.get('inactive'):
                latest=r['charges'][0]
                add('price',[r['id'],latest],2,name=r['name'],amount=-latest['amount'],
                    old=-r['charges'][1]['amount'],day=latest['day'])

    week=today-timedelta(days=6)
    if 'duplicate' not in prefs.muted:
        flags=workspace.review_signals(c,week,today)
        for t in c.execute('SELECT t.* FROM register_transactions t WHERE '+workspace.PENDING+
                           ' AND length(t.ignored)=0 AND t.amount<0 AND t.posted<=?',(week.isoformat(),today.isoformat(),today.isoformat())):
            if flags.get(t['id'],('',))[0]=='duplicate':
                add('duplicate',[t['id'],t['merchant'],t['posted'],t['amount']],1,
                    name=t['merchant'],amount=-t['amount'],account=t['account_id'],day=t['posted'],
                    start=(t['reporting_date'] if t['reporting_date']!=t['posted'] else (date.fromisoformat(t['posted'])-timedelta(days=1)).isoformat()))

    if 'budget' not in prefs.muted:
        first=today.replace(day=1)
        totals={r['name']:r['amount'] for r in finance.spending(
            finance.eligible(c,first,today+timedelta(days=1)),'category')}
        for category,cap in c.execute('SELECT category,amount FROM fm_budgets WHERE amount>0'):
            spent=totals.get(category,0)
            if spent*100>=prefs.threshold*cap:
                add('budget',[first.isoformat(),category,cap,spent>=cap],2,name=category,
                    amount=spent,limit=cap,percent=spent*100//cap)

    if 'paycheck' not in prefs.muted:
        for t in c.execute("""SELECT t.*,d.period FROM transactions t LEFT JOIN pp_deposit d ON d.tx_id=t.id
            WHERE t.amount>0 AND t.posted BETWEEN ? AND ? AND t.ignored=''
            AND NOT EXISTS(SELECT 1 FROM plaid_removed p WHERE p.tx_id=t.id)
            AND (d.period IS NOT NULL OR (lower(trim(t.category)) IN ('income','paycheck','payroll')
            AND (lower(t.merchant) LIKE '%payroll%' OR EXISTS(SELECT 1 FROM pp_period p
              WHERE p.source=t.account_id AND p.paycheck=t.amount AND abs(julianday(t.posted)-julianday(p.start))<=3))))""",
            (week.isoformat(),today.isoformat())):
            add('paycheck',[t['id'],t['amount'],t['posted']],3,name=t['merchant'],amount=t['amount'],
                day=t['posted'],confirmed=t['period'] is not None)
    return dict(settings=prefs.model_dump(),items=sorted(items,key=lambda a:(a['priority'],a.get('day',''),a['name'])))


def install(app,db,init):
    @app.get('/api/alerts')
    def get_alerts(as_of:date):
        if not 1901<=as_of.year<=9998:
            raise HTTPException(422,'Unsupported alert date')
        init()
        with db() as c:
            c.execute('BEGIN')
            return build(c,as_of)

    @app.put('/api/alerts/settings')
    def configure(v:Settings):
        init()
        with db() as c:
            c.execute('INSERT OR REPLACE INTO alert_preferences VALUES(1,?)',(v.model_dump_json(),))
        return {'ok':True}

    @app.post('/api/alerts/state')
    def acknowledge(v:Action):
        if any(len(k)!=64 or any(ch not in '0123456789abcdef' for ch in k) for k in v.keys):
            raise HTTPException(422,'Invalid alert key')
        init()
        with db() as c:
            if v.action=='restore':
                c.executemany('DELETE FROM alert_state WHERE token=?',[(k,) for k in v.keys])
            else:
                sql='INSERT OR IGNORE' if v.action=='read' else 'INSERT OR REPLACE'
                c.executemany(sql+' INTO alert_state VALUES(?,?)',[(k,v.action) for k in v.keys])
        return {'ok':True}
