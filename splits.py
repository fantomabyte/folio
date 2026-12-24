"""Local category allocations. Bank records and their amounts remain unchanged."""
import json
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field


def ensure_schema(c):
    c.execute('''CREATE TABLE IF NOT EXISTS tx_splits(
        tx_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
        bank_amount INTEGER NOT NULL, parts TEXT NOT NULL CHECK(json_valid(parts)))''')
    # If a bank changes the amount, keep the old allocations for review but use
    # the actual bank amount until the user explicitly repairs the split.
    c.execute('''CREATE VIEW IF NOT EXISTS effective_transactions AS
        SELECT t.id,t.account_id,t.posted,t.merchant,t.amount,t.category,t.note,t.ignored,t.tags
        FROM transactions t WHERE NOT EXISTS
        (SELECT 1 FROM tx_splits s WHERE s.tx_id=t.id AND s.bank_amount=t.amount)
        UNION ALL
        SELECT t.id,t.account_id,t.posted,t.merchant,
        CAST(json_extract(p.value,'$.amount') AS INTEGER),json_extract(p.value,'$.category'),
        json_extract(p.value,'$.note'),json_extract(p.value,'$.ignored'),json_extract(p.value,'$.tags')
        FROM transactions t JOIN tx_splits s ON s.tx_id=t.id AND s.bank_amount=t.amount
        JOIN json_each(s.parts) p''')


    # Keep the bank date intact for sync, reconciliation and duplicate detection.
    c.execute('''CREATE TABLE IF NOT EXISTS tx_dates(
        tx_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
        reporting_date TEXT NOT NULL)''')
    c.execute('''CREATE VIEW IF NOT EXISTS register_transactions AS
        SELECT t.*,coalesce(d.reporting_date,t.posted) reporting_date
        FROM transactions t LEFT JOIN tx_dates d ON d.tx_id=t.id''')
    c.execute('''CREATE VIEW IF NOT EXISTS reporting_allocations AS
        SELECT e.*,coalesce(d.reporting_date,e.posted) reporting_date
        FROM effective_transactions e LEFT JOIN tx_dates d ON d.tx_id=e.id''')


class Part(BaseModel):
    amount:int=Field(strict=True,ge=-100000000000,le=100000000000)
    category:str=Field(min_length=1,max_length=200)
    note:str=Field(default='',max_length=12000)
    ignored:Literal['','budget','everything']=''
    tags:str=Field(default='',max_length=2000)


class Split(BaseModel):
    expected_amount:int=Field(strict=True)
    parts:list[Part]=Field(max_length=50)


def snapshot(c,txid):
    s=c.execute('SELECT bank_amount,parts FROM tx_splits WHERE tx_id=?',(txid,)).fetchone()
    return {'split': {'bank_amount':s['bank_amount'],'parts':json.loads(s['parts'])} if s else None}


def restore(c,txid,value):
    s=value['split']
    if s is None:c.execute('DELETE FROM tx_splits WHERE tx_id=?',(txid,))
    else:c.execute('INSERT INTO tx_splits VALUES(?,?,?) ON CONFLICT(tx_id) DO UPDATE SET bank_amount=excluded.bank_amount,parts=excluded.parts',(txid,s['bank_amount'],json.dumps(s['parts'],ensure_ascii=False)))


def attach(c,rows):
    for t in rows:
        s=snapshot(c,t['id'])['split']
        t['splits']=s['parts'] if s else []
        t['split_stale']=bool(s and s['bank_amount']!=t['amount'])
    return rows


def install(app,db,init):
    @app.put('/api/transactions/{id}/splits')
    def save_split(id:int,v:Split):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            t=c.execute('SELECT amount FROM transactions WHERE id=? AND NOT EXISTS (SELECT 1 FROM plaid_removed WHERE tx_id=?)',(id,id)).fetchone()
            if t is None:raise HTTPException(404,'Transaction not found')
            if t['amount']!=v.expected_amount:raise HTTPException(409,'Bank amount changed. Reload and review allocations.')
            parts=[p.model_dump() for p in v.parts]
            for p in parts:
                p['category']=p['category'].strip()
                if not p['category'] or not p['amount'] or (p['amount']>0)!=(t['amount']>0):raise HTTPException(422,'Each allocation requires a category and a nonzero amount in the transaction direction')
            if parts and (len(parts)<2 or sum(p['amount'] for p in parts)!=t['amount']):raise HTTPException(422,'At least two allocations must equal the original transaction amount exactly')
            before=snapshot(c,id)
            after={'split':{'bank_amount':t['amount'],'parts':parts} if parts else None}
            if before!=after:
                restore(c,id,after)
                c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(id,json.dumps(before),json.dumps(after)))
        return {'ok':True}
