"""Local operational diagnostics and audited, optimistic bulk transaction edits."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field
from workspace import catalog, tags_of
from scheduled_backup import AUTO_NAME


def ensure(c):
    c.execute('CREATE TABLE IF NOT EXISTS operational_sync_log(id INTEGER PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL, code TEXT NOT NULL, occurred TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
    c.execute('CREATE INDEX IF NOT EXISTS transactions_amount_posted_idx ON transactions(amount,posted)')
    c.execute('CREATE INDEX IF NOT EXISTS transactions_account_posted_idx ON transactions(account_id,posted DESC,id DESC)')


def record(c,source,status,code=''):
    ensure(c)
    c.execute('INSERT INTO operational_sync_log(source,status,code) VALUES(?,?,?)',(source,status,code))
    c.execute('DELETE FROM operational_sync_log WHERE id NOT IN (SELECT id FROM operational_sync_log ORDER BY id DESC LIMIT 500)')


class Selected(BaseModel):
    id:int=Field(gt=0)
    category:str
    tags:str
    ignored:Literal['','budget','everything']


class Bulk(BaseModel):
    selected:list[Selected]=Field(min_length=1,max_length=100)
    category:str|None=Field(default=None,max_length=200)
    tags:str|None=Field(default=None,max_length=2000)
    tag_mode:Literal['add','replace']='add'
    ignored:Literal['','budget','everything']|None=None


def bulk(c,v):
    if len({r.id for r in v.selected})!=len(v.selected):raise HTTPException(422,'Duplicate transaction selection')
    if v.category is None and v.tags is None and v.ignored is None:raise HTTPException(422,'Choose at least one field to update')
    labels=catalog(c)
    if v.category is not None and v.category not in labels['categories']:raise HTTPException(422,'Select an existing category')
    tags=list(dict.fromkeys(tags_of(v.tags or '')))
    if not set(tags)<=set(labels['tags']):raise HTTPException(422,'Select existing tags')
    changed=0
    for expected in v.selected:
        old=c.execute('''SELECT category,tags,ignored,note FROM transactions t WHERE id=? AND NOT EXISTS(SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id) AND NOT EXISTS(SELECT 1 FROM tx_splits s WHERE s.tx_id=t.id)''',(expected.id,)).fetchone()
        if not old or any(old[k]!=getattr(expected,k) for k in ('category','tags','ignored')):raise HTTPException(409,'A selected transaction changed, disappeared or is split. Reload and retry; no changes saved.')
        before=dict(old);after=before.copy()
        if v.category is not None:after['category']=v.category
        if v.ignored is not None:after['ignored']=v.ignored
        if v.tags is not None:after['tags']=', '.join(dict.fromkeys((tags_of(old['tags']) if v.tag_mode=='add' else [])+tags))
        if before==after:continue
        c.execute('UPDATE transactions SET category=?,tags=?,ignored=? WHERE id=?',(after['category'],after['tags'],after['ignored'],expected.id))
        c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)',(expected.id,json.dumps(before),json.dumps(after)));changed+=1
    return {'changed':changed,'selected':len(v.selected)}


def duplicate_groups(c):
    # Same account, posting date, signed amount, and case-insensitive merchant. Flags only.
    return [dict(r) for r in c.execute('''SELECT t.account_id,a.name account_name,t.posted,MIN(t.merchant) merchant,t.amount,COUNT(*) count,GROUP_CONCAT(t.id) ids FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE NOT EXISTS(SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id) GROUP BY t.account_id,t.posted,t.amount,lower(trim(t.merchant)) HAVING COUNT(*)>1 ORDER BY t.posted DESC LIMIT 50''')]


def backup_status(directory):
    try:
        files=sorted((p for p in directory.iterdir() if AUTO_NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()),key=lambda p:p.name,reverse=True)
        if not files:return {'available':False}
        p=files[0];stamp=datetime.fromtimestamp(p.stat().st_mtime,timezone.utc)
        return {'available':True,'last_local':stamp.isoformat(timespec='seconds'),'age_hours':round((datetime.now(timezone.utc)-stamp).total_seconds()/3600,1),'count':len(files)}
    except OSError:return {'available':False}


def install(app,db,init,live):
    @app.post('/api/transactions/bulk')
    def edit(v:Bulk):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return bulk(c,v)

    @app.get('/api/health')
    def health():
        init()
        with db() as c:
            ensure(c)
            # No credentials, account IDs from providers, or raw messages exposed.
            integrity=all(r[0]=='ok' for r in c.execute('PRAGMA quick_check'))
            banks=[dict(r) for r in c.execute('SELECT institution,synced_at,attempted_at,error_code FROM plaid_items i LEFT JOIN plaid_sync_status s ON i.item_id=s.item_id ORDER BY institution')]
            history=[dict(r) for r in c.execute('SELECT source,status,code,occurred FROM operational_sync_log ORDER BY id DESC LIMIT 50')]
            duplicates=duplicate_groups(c)
        return {'database_ok':integrity,'banks':banks,'history':history,'duplicates':duplicates,'backup':backup_status(Path.home()/'Backups'/'folio-encrypted') if live() else {'available':False},'live':live()}
