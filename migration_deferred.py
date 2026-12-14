"""Apply additional explicitly reviewed Rocket Money rows after initial import.

No bank requests. A fresh plan, verified encrypted backup and atomic write are required.
"""
import argparse
from contextlib import closing
from datetime import date, timedelta
import getpass
import json
import os
from pathlib import Path
import sqlite3

import backup
from migration import PRIVATE, ROOT, digest
from migration_execution import LIVE, dump, fingerprint, private_path, stage_connection, tx_row
from migration_production import LEDGER, PROTECTED, create_verified_backup, protected_state
from migration_rehearsal import FIELDS, copy_to_memory
from migration_review import approved_decisions, manual_decisions, verify_manual_link

RUNS = 'rm_deferred_runs'
CHANGES = 'rm_deferred_changes'


def ledger(c, mapping, report, review, decisions):
    approved_decisions(report, review, mapping, decisions)
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not set((*LEDGER, *PROTECTED)).issubset(names) or 'rm_stage' in names:
        raise ValueError('A committed production migration is required')
    batches = c.execute('SELECT * FROM rm_batch').fetchall()
    if len(batches) != 1 or batches[0]['status'] != 'applied':
        raise ValueError('Expected one applied production batch')
    batch = batches[0]['id']
    original = json.loads(c.execute('SELECT document_json FROM rm_decision_document WHERE batch_id=?', (batch,)).fetchone()[0])
    approved_decisions(report, review, mapping, original)
    rows = {r['line']: dict(r) for r in c.execute('SELECT * FROM rm_sources WHERE batch_id=? ORDER BY line', (batch,))}
    if (len(rows) != len(report['rows']) or any(p['line'] not in rows or
            json.loads(rows[p['line']]['source_json']) != p or rows[p['line']]['source_id'] != p['source_id']
            for p in report['rows']) or any((r['tx_id'] is None) != (r['disposition'] == 'deferred') for r in rows.values())):
        raise ValueError('Original source ledger does not match preview')
    if (RUNS in names) != (CHANGES in names):
        raise ValueError('Incomplete deferred journal')
    previous = original
    if RUNS in names:
        latest = c.execute(f'SELECT document_json FROM {RUNS} ORDER BY seq DESC LIMIT 1').fetchone()
        if latest:
            previous = json.loads(latest[0])
            approved_decisions(report, review, mapping, previous)
    if c.execute('SELECT 1 FROM rm_sources s LEFT JOIN transactions t ON t.id=s.tx_id WHERE s.tx_id IS NOT NULL AND t.id IS NULL').fetchone():
        raise ValueError('A previously reconciled source has a missing transaction')
    return batch, rows, previous


def check_new_candidate(c, p):
    # The original UI displays old candidates. Refuse to execute a choice if a
    # new or changed active bank candidate could affect its interpretation.
    days = [date.fromisoformat(p[k]) for k in ('posted','original_date')]
    lo, hi = min(days)-timedelta(days=3), max(days)+timedelta(days=3)
    original = {t['id']: (t['posted'], t['merchant']) for t in p['candidates']}
    for t in c.execute("SELECT id,posted,merchant FROM transactions WHERE account_id=? AND amount=? AND posted BETWEEN ? AND ? AND substr(external_key,1,6)='plaid:' AND NOT EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=transactions.id)",
                       (p['target_id'],p['amount'],lo.isoformat(),hi.isoformat())):
        if min(abs((date.fromisoformat(t['posted'])-d).days) for d in days) <= 3 and original.get(t['id']) != (t['posted'],t['merchant']):
            raise ValueError('New or changed bank candidate; defer this row')


def execute(c, mapping, report, review, decisions):
    """Mutate only inside caller-owned transaction; plan invokes on a RAM copy."""
    if not c.in_transaction:
        raise ValueError('Transaction required')
    batch, rows, previous = ledger(c,mapping,report,review,decisions)
    protected = protected_state(c)
    n0, sum0 = c.execute('SELECT COUNT(*),COALESCE(SUM(amount),0) FROM transactions').fetchone()
    deferred0 = sum(r['tx_id'] is None for r in rows.values())
    claimed = {r['tx_id'] for r in rows.values() if r['tx_id'] is not None}
    targets = {t['id']:t for t in mapping['targets']}
    current = {r['id']:dict(r) for r in c.execute('SELECT * FROM accounts')}
    approved = approved_decisions(report,review,mapping,decisions)
    manual = manual_decisions(review,decisions)
    stats = dict(historical_insertions=0, manual_links=0, duplicate_rows=0, approved_pairs=0)
    changes = []
    added = 0

    def check_account(p):
        t = current.get(p['target_id'])
        old = targets.get(p['target_id'])
        if not t or not old or any(t[k] != old[k] for k in ('institution','kind')):
            raise ValueError('Destination account identity changed')

    def preserve(p, disposition, txid):
        r = rows[p['line']]
        if r['tx_id'] is not None:
            raise ValueError('Previously resolved row cannot be reassigned')
        check_account(p)
        check_new_candidate(c,p)
        t = tx_row(c,txid)
        if t is None or t['account_id'] != p['target_id'] or t['amount'] != p['amount']:
            raise ValueError('Destination transaction identity changed')
        if c.execute('SELECT 1 FROM plaid_removed WHERE tx_id=?',(txid,)).fetchone():
            raise ValueError('Destination transaction is removed')
        updated = c.execute("UPDATE rm_sources SET disposition=?,tx_id=? WHERE batch_id=? AND line=? AND disposition='deferred' AND tx_id IS NULL",
                            (disposition,txid,batch,p['line']))
        if updated.rowcount != 1:
            raise ValueError('Source row no longer deferred')
        changes.append((p['line'],disposition,txid,dump(t)))
        r.update(disposition=disposition,tx_id=txid)

    def insert(p):
        nonlocal added
        check_account(p)
        check_new_candidate(c,p)
        txid = c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags,external_key) VALUES(?,?,?,?,?,?,?,?,?)',
                         (p['target_id'],p['posted'],p['merchant'],p['amount'],*(p[k] for k in FIELDS),
                          'rm:'+digest([p['source_id'],p['line'],p]))).lastrowid
        preserve(p,'inserted',txid)
        claimed.add(txid)
        stats['historical_insertions'] += 1
        added += p['amount']
        return txid

    for group in review['groups']:
        key = str(group['lines'][0])
        old = previous['decisions'].get(key,{})
        new = decisions['decisions'].get(key,{})
        resolved = [p for p in group['rows'] if rows[p['line']]['tx_id'] is not None]
        if resolved:
            if old.get('action') == 'approve_pair':
                if new.get('action') != 'approve_pair' or len(resolved) != len(group['rows']):
                    raise ValueError('An applied pair cannot be changed')
                continue
            if old.get('action') != 'resolve_rows' or new.get('action') != 'resolve_rows':
                raise ValueError('Applied row decisions cannot be changed')
            for p in resolved:
                line = str(p['line'])
                if old['rows'][line] != new['rows'][line]:
                    raise ValueError('Applied row decisions cannot be changed')
        if key in approved:
            a,b = group['rows']
            txid = insert(a)
            preserve(b,'approved_alias',txid)
            stats['duplicate_rows'] += 1
            stats['approved_pairs'] += 1
        elif key in manual:
            primary, aliases, _ = manual[key]
            destinations = {}
            for p,candidate in primary:
                existing = rows[p['line']]['tx_id']
                if existing is not None:
                    destinations[p['line']] = existing
                    continue
                if candidate is None:
                    txid = insert(p)
                else:
                    txid = verify_manual_link(c,p,candidate)
                    if txid in claimed:
                        raise ValueError('Existing transaction already reconciled')
                    preserve(p,'manual_link_keep_folio',txid)
                    claimed.add(txid)
                    stats['manual_links'] += 1
                destinations[p['line']] = txid
            for p,line in aliases:
                if rows[p['line']]['tx_id'] is not None:
                    continue
                txid = destinations[line]
                t = tx_row(c,txid)
                primary_row = next(x for x,_ in primary if x['line'] == line)
                # If the primary was previously linked, its date/identity may
                # have changed since the saved decision. Revalidate it now.
                if t is None or t['posted'] not in {primary_row['posted'],primary_row['original_date'],
                        *(x['posted'] for x in primary_row['candidates'] if x['id'] == txid)}:
                    raise ValueError('Duplicate primary changed')
                preserve(p,'manual_duplicate',txid)
                stats['duplicate_rows'] += 1

    n1, sum1 = c.execute('SELECT COUNT(*),COALESCE(SUM(amount),0) FROM transactions').fetchone()
    total, reconciled = c.execute('SELECT COUNT(*),COUNT(tx_id) FROM rm_sources WHERE batch_id=?',(batch,)).fetchone()
    if (n1 != n0+stats['historical_insertions'] or sum1 != sum0+added or total != len(report['rows'])
            or total-reconciled != deferred0-len(changes) or len(changes) != sum(stats[k] for k in ('historical_insertions','manual_links','duplicate_rows'))
            or protected_state(c) != protected or c.execute('PRAGMA foreign_key_check').fetchone()
            or [tuple(r) for r in c.execute('PRAGMA integrity_check')] != [('ok',)]):
        raise ValueError('Deferred import integrity checks failed')
    result = dict(stats, source_rows_resolved=len(changes), deferred_before=deferred0,
                  deferred_after=total-reconciled, transactions_before=n0, transactions_after=n1,
                  count_check='PASS', signed_amount_check='PASS', account_balance_check='PASS',
                  source_ledger_check='PASS', foreign_key_check='PASS')
    if changes:
        c.execute(f'CREATE TABLE IF NOT EXISTS {RUNS}(seq INTEGER PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES rm_batch(id),document_json TEXT NOT NULL,stats_json TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        c.execute(f'CREATE TABLE IF NOT EXISTS {CHANGES}(seq INTEGER NOT NULL REFERENCES {RUNS}(seq),line INTEGER NOT NULL,disposition TEXT NOT NULL,tx_id INTEGER NOT NULL,transaction_json TEXT NOT NULL,PRIMARY KEY(seq,line))')
        seq = c.execute(f'INSERT INTO {RUNS}(batch_id,document_json,stats_json) VALUES(?,?,?)',(batch,dump(decisions),dump(result))).lastrowid
        c.executemany(f'INSERT INTO {CHANGES} VALUES(?,?,?,?,?)',((seq,*r) for r in changes))
        if c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Deferred journal integrity check failed')
    return result


def plan(c, mapping, report, review, decisions):
    if c.execute('PRAGMA database_list').fetchone()[2] or c.in_transaction:
        raise ValueError('Plan requires an idle RAM snapshot')
    batch, rows, previous = ledger(c,mapping,report,review,decisions)
    before = digest([batch, fingerprint(c), list(rows.values()),previous,decisions])
    c.execute('BEGIN')
    try:
        result = execute(c,mapping,report,review,decisions)
        return result,digest([before,result])
    finally:
        c.rollback()


def apply(root, mapping, report, review, decisions, confirmation, directory, password):
    live = backup.private_file(root / backup.FILES[2])
    if (root/'data').is_symlink() or live.stat().st_nlink != 1:
        raise ValueError('Private live database required')
    with closing(stage_connection(live)) as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            with closing(copy_to_memory(live)) as memory:
                expected, token = plan(memory,mapping,report,review,decisions)
            if token != confirmation or not expected['source_rows_resolved']:
                raise ValueError('Fresh plan with actionable decisions required')
            destination = create_verified_backup(root,directory,password)
            print('Verified pre-resolution backup:',destination,flush=True)
            result = execute(c,mapping,report,review,decisions)
            if result != expected:
                raise ValueError('Live resolution differs from plan')
            c.commit()
            return result,destination
        except BaseException:
            c.rollback()
            raise


def main():
    if (ROOT / 'data' / '.production-retired').exists():
        raise SystemExit('Production retired on this host; use the primary server.')
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('plan','apply'))
    for name in ('mapping','report','review','decisions'):
        p.add_argument('--'+name, required=True)
    p.add_argument('--confirm')
    p.add_argument('--backup-directory',type=Path,default=Path.home()/'Backups'/'folio-encrypted')
    args = p.parse_args()
    try:
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('Private imports directory required')
        inputs = tuple(json.loads(private_path(getattr(args,n)).read_text(encoding='utf-8')) for n in ('mapping','report','review','decisions'))
        if args.action == 'plan':
            with closing(copy_to_memory(LIVE)) as c:
                result,token = plan(c,*inputs)
            print(json.dumps(dict(mode='DEFERRED_PLAN_ONLY',**result,confirmation=token),indent=2))
            print('No live writes.')
        else:
            if not args.confirm:
                raise ValueError('Confirmation digest required')
            password = getpass.getpass('Backup passphrase (16+ characters): ')
            if len(password)<16 or password != getpass.getpass('Confirm backup passphrase: '):
                raise ValueError('Invalid passphrase confirmation')
            if input('Folio and Migration Center stopped? Type RESOLVE LIVE: ') != 'RESOLVE LIVE':
                raise ValueError('Canceled')
            result,_ = apply(ROOT,*inputs,args.confirm,args.backup_directory,password)
            print(json.dumps(dict(mode='DEFERRED_RESOLUTION_COMMITTED',**result),indent=2))
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError,IndexError):
        raise SystemExit('Deferred resolution refused. Verify original inputs, unchanged applied decisions, current bank candidates, fresh plan and backup. No successful commit reported.') from None


if __name__ == '__main__':
    main()
