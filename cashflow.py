"""Read-only projections from synced balances, schedules and open paycheck plans."""
from datetime import date, timedelta
from fastapi import HTTPException
from pydantic import BaseModel, Field
import finance
import planning


class Minimum(BaseModel):
    cents: int = Field(strict=True, ge=0, le=100000000000)


def build(c, today):
    accounts = planning.rows(c, """SELECT a.id,a.name,a.balance,coalesce(m.cents,0) AS minimum
        FROM accounts a LEFT JOIN cash_minimum m ON a.id=m.account WHERE a.kind='cash' ORDER BY a.id""")
    start = today.isoformat()
    horizon = (today + timedelta(days=59)).isoformat()
    periods = planning.rows(c, """SELECT start,source FROM pp_period WHERE closed IS NULL
        AND start BETWEEN ? AND ? ORDER BY start""", ((today-timedelta(days=13)).isoformat(), horizon))
    schedules, late = finance.upcoming(c, today, 59)
    pending = [e for e in late+schedules if e['forecast'] and e['amount']]
    upcoming = [dict(e) for e in late+schedules if e['amount']<0]
    events, notes = [], []
    names = {a['id']:a['name'] for a in accounts}
    source = payday = None

    def add(account, when, label, amount, kind):
        if account in names and amount:
            events.append(dict(account=account, date=max(start,when), name=label, amount=amount, kind=kind))

    for period in periods:
        anchor = period['start']
        plan = planning.dashboard(c,anchor)
        payer = period['source']
        until = (planning.end(anchor)+timedelta(days=1)).isoformat()
        if anchor <= start:
            source, payday = payer, until
        if plan['issues']:
            notes.append('Check unresolved planning issues before spending.')
        # Consume only one matching calendar occurrence per planned bill, including
        # completed bills. The planned account takes priority over a generic schedule.
        dates = {}
        for item in plan['items']:
            if item['kind']=='bill':
                match = next((e for e in pending if anchor<=e['date']<until
                              and e.get('funding',item['account'])==item['account'] and e['amount']==-item['amount']
                              and e['name'].strip().casefold()==item['name'].strip().casefold()),None)
                when = anchor
                if match:
                    pending.remove(match)
                    when = match['date']
                dates[f"bill-{item['id']}-{item['account']}"] = when
                occurrence = next((e for e in upcoming if 'account' not in e and anchor<=e['date']<until
                                   and e.get('funding',item['account'])==item['account'] and e['amount']==-item['amount'] and e['name'].strip().casefold()==item['name'].strip().casefold()),None)
                if occurrence is not None:
                    occurrence.update(autopay=bool(item['autopay']),account=item['account'])
                elif item['amount']:
                    occurrence=dict(name=item['name'],amount=-item['amount'],date=anchor,source='plan',
                                    autopay=bool(item['autopay']),account=item['account'],estimated=not item['confirmed'])
                    upcoming.append(occurrence)
                if not item['autopay'] and any(t['key']==f"bill-{item['id']}-{item['account']}" and t['complete'] for t in plan['tasks']):
                    if occurrence is not None:
                        upcoming.remove(occurrence)
                if item['autopay']:
                    add(item['account'],when,item['name'],-item['amount'],'Autopay')
            elif item['autopay'] and item['account']!=payer:
                add(payer,anchor,item['name'],-item['amount'],'Automatic saving')
                add(item['account'],anchor,item['name'],item['amount'],'Automatic saving')
        for task in plan['tasks']:
            if task['complete']:
                continue
            src,dst,n = task['source'],task['destination'],task['amount']
            kind = task['kind']
            if kind=='Bill':
                add(src,dates[task['key']],dst,-n,kind)
                continue
            status = task.get('status')
            if status in ('debit','credit','review') or task['changed']:
                notes.append('Verify incomplete or changed transfers in Planning.')
            if status!='debit':
                add(src,anchor,'To '+names.get(dst,'card'),-n,kind)
            if kind=='Transfer' and status not in ('credit','review'):
                add(dst,anchor,'From '+names.get(src,'account'),n,kind)
    for e in pending:
        if e['amount']>0 and e['date']<=start:
            continue
        add(e.get('funding',source),e['date'],e['name'],e['amount'],'Overdue' if e['date']<start else 'Scheduled')
    if source not in names:
        source = None
        notes.append('Open a paycheck plan covering today to see Safe to Spend and scheduled cash flow.')
    events.sort(key=lambda e:(e['date'],e['amount']>0,e['name']))
    # Suggest only unique one-to-one matches. Never change a checklist or bank record.
    posted = planning.rows(c, """SELECT id,merchant,amount,account_id,posted FROM transactions t
        WHERE posted BETWEEN ? AND ? AND amount<0 AND NOT EXISTS
        (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id)""",((today-timedelta(days=62)).isoformat(),start))
    candidates={}
    for i,e in enumerate(upcoming):
        if e['source']=='plan' or abs((date.fromisoformat(e['date'])-today).days)>59:
            continue
        candidates[i]=[t['id'] for t in posted if t['amount']==e['amount']
            and t['merchant'].strip().casefold()==e['name'].strip().casefold()
            and e.get('account',e.get('funding',t['account_id']))==t['account_id']
            and abs((date.fromisoformat(t['posted'])-date.fromisoformat(e['date'])).days)<=3]
    from collections import Counter
    counts=Counter(key for matches in candidates.values() for key in matches)
    for i,matches in candidates.items():
        if len(matches)==1 and counts[matches[0]]==1:
            upcoming[i]['possible']=True
    return dict(upcoming=sorted(upcoming,key=lambda e:e['date']),today=start, accounts=accounts, source=source, payday=payday,
                events=events, notes=list(dict.fromkeys(notes)),
                coverage=max((planning.end(p['start']).isoformat() for p in periods),default=None))


def install(app,db,init):
    @app.get('/api/cash-flow')
    def forecast(as_of:date):
        init()
        with db() as c:
            c.execute('BEGIN')
            return build(c,as_of)

    @app.put('/api/cash-flow/minimum/{account}')
    def minimum(account:int, value:Minimum):
        init()
        with db() as c:
            if not c.execute("SELECT 1 FROM accounts WHERE kind='cash' AND id=?",(account,)).fetchone():
                raise HTTPException(404,'Cash account unavailable')
            c.execute('INSERT OR REPLACE INTO cash_minimum(account,cents) VALUES (?,?)',(account,value.cents))
        return {'ok':True}
