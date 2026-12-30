"""Monthly reports and manual, non-posting savings and loan trackers."""
from datetime import date, timedelta
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field
import finance as f


class Tracker(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r'\S')
    kind: Literal['Savings', 'Sinking fund', 'Debt']
    balance: int = Field(ge=0, le=10**12)
    target: int = Field(gt=0, le=10**12)
    monthly: int = Field(gt=0, le=10**12)
    apr: int = Field(ge=0, le=10000)
    extra: int = Field(ge=0, le=10**12)


def ensure(c):
    c.execute('''CREATE TABLE IF NOT EXISTS insight_trackers(
        id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,kind TEXT,balance INTEGER,
        target INTEGER,monthly INTEGER,apr INTEGER,extra INTEGER)''')


def payoff(balance, apr, payment):
    interest = 0
    for n in range(1201):
        if balance <= 0:
            return dict(months=n, interest=interest)
        charge = (balance * apr + 60000) // 120000
        if charge >= payment:
            break
        balance += charge - payment
        interest += charge
    return None


def trackers(c):
    result = f.dicts(c, 'SELECT * FROM insight_trackers ORDER BY id')
    for t in result:
        if t['kind'] == 'Debt':
            t['base'] = payoff(t['balance'], t['apr'], t['monthly'])
            t['plan'] = payoff(t['balance'], t['apr'], t['monthly'] + t['extra'])
        else:
            t['months'] = max(0, -((t['balance'] - t['target']) // t['monthly']))
    return result


def report(c, day, span, category):
    first = day.replace(day=1)
    prior = f.shift_month(first, -1)
    end = day + timedelta(days=1)
    cutoff = first if end.month != first.month else min(first, prior + timedelta(days=day.day))
    start = f.shift_month(first, 1-span) if span else first.replace(month=1)
    rows = f.eligible(c, min(start, prior), end)
    current = [r for r in rows if r['posted'] >= first.isoformat()]
    previous = [r for r in rows if prior.isoformat() <= r['posted'] < cutoff.isoformat()]
    def groups(data):
        return {r['name']:r['amount'] for r in f.spending(data,'category')}
    a, b = groups(current), groups(previous)
    caps = dict(c.execute('SELECT category,amount FROM fm_budgets WHERE amount>0'))
    changes = [dict(name=k, amount=a.get(k,0), prior=b.get(k,0), cap=caps.get(k))
               for k in sorted(a.keys() | b.keys())]
    changes.sort(key=lambda r: -abs(r['amount']-r['prior']))
    trend = []
    while start <= first:
        stop = min(end, f.shift_month(start,1))
        month = [r for r in rows if start.isoformat() <= r['posted'] < stop.isoformat()
                 and (not category or category == r['category'])]
        trend.append(dict(start=start,end=stop-timedelta(days=1),amount=f.totals(month)['expense']))
        start = stop
    plans = f.dicts(c, f.TRACKED+" WHERE r.kind='subscription'")
    def subscription(r):
        return any(p['merchant'].strip().casefold()==r['merchant'].strip().casefold()
                   and p['account_id'] in (None,r['account_id']) for p in plans)
    expenses = sorted((r for r in current if r['amount']<0),key=lambda r:r['amount'])
    # Each split part contributes to category totals, but the largest-expense
    # list ranks actual purchases by their included amount, once per bank ID.
    purchases = {}
    for r in expenses:
        if r['id'] not in purchases:
            purchases[r['id']] = dict(r)
        else:
            item = purchases[r['id']]
            item['amount'] += r['amount']
            if item['category'] != r['category']:
                item['category'] = 'Split'
    largest = sorted(purchases.values(), key=lambda r: (r['amount'], r['id']))[:3]
    snapshots = list(c.execute('SELECT day,total FROM fm_net_worth WHERE day BETWEEN ? AND ? ORDER BY day',
                               ((first-timedelta(days=1)).isoformat(),day.isoformat())))
    worth = None
    if len(snapshots)>1:
        worth = dict(start=snapshots[0][0],end=snapshots[-1][0],change=snapshots[-1][1]-snapshots[0][1])
    return dict(current=f.totals(current),previous=f.totals(previous),prior=prior,until=cutoff-timedelta(days=1),
                changes=changes,trend=trend,categories=sorted(groups(rows)),top=largest,worth=worth,
                subscriptions=sum(-r['amount'] for r in expenses if subscription(r)),
                merchants=f.spending(current,'merchant')[:1],trackers=trackers(c))


def install(app,db,init):
    @app.get('/api/insights')
    def get(day:date,span:int=6,category:str=''):
        if span not in (0,3,6,12) or not 1901<=day.year<=9998:
            raise HTTPException(422,'Invalid period')
        init()
        with db() as c:
            c.execute('BEGIN')
            return report(c,day,span,category)

    @app.post('/api/insights/tracker')
    def save(t:Tracker, item:int=0):
        init()
        with db() as c:
            values=t.model_dump()
            if item:
                fields=','.join(k+'=?' for k in values)
                if not c.execute('UPDATE insight_trackers SET '+fields+' WHERE id=?',(*values.values(),item)).rowcount:
                    raise HTTPException(404,'Tracker missing')
            else:
                c.execute('INSERT INTO insight_trackers VALUES(NULL,?,?,?,?,?,?,?)',tuple(values.values()))
        return {'ok':True}

    @app.delete('/api/insights/tracker/{item}')
    def remove(item:int):
        init()
        with db() as c:
            c.execute('DELETE FROM insight_trackers WHERE id=?',(item,))
        return {'ok':True}
