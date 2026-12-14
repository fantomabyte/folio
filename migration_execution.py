"""Commit and undo a migration on a private, credential-free staging database only."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3
from contextlib import closing

from migration import PRIVATE, ROOT, digest, read_snapshot
from migration_rehearsal import (FIELDS, DEFAULTS, copy_to_memory,
                                 validated_review, rehearsal)
from migration_review import (triage, approved_decisions, selected_pairs, manual_decisions,
                              verify_manual_link)

MARKER = 'folio-rm-stage-v1'
LIVE = ROOT / 'data' / 'plaid-live.sqlite3'


def stage_connection(path):
    c = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c


def fingerprint(c):
    return digest([read_snapshot(c), [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]])


def assert_stage(c):
    if c.execute('PRAGMA database_list').fetchone()[2] == '':
        raise ValueError('Persistent staging database required')
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'plaid_items' in names or 'rm_stage' not in names:
        raise ValueError('Not a credential-free staging database')
    if c.execute('SELECT marker FROM rm_stage').fetchone()[0] != MARKER:
        raise ValueError('Invalid staging marker')


def copy_stage(memory, c):
    """Copy only financial tables needed for the planner, not tokens or credentials."""
    if memory.execute('PRAGMA database_list').fetchone()[2] != '':
        raise ValueError('Source must be a memory snapshot')
    c.execute('BEGIN IMMEDIATE')
    try:
        for name in ('accounts', 'transactions'):
            schema = memory.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()[0]
            c.execute(schema)
            rows = memory.execute(f'SELECT * FROM {name}')
            placeholders = ','.join('?' for _ in rows.description)
            c.executemany(f'INSERT INTO {name} VALUES({placeholders})', rows)
        c.execute('CREATE TABLE plaid_accounts(local_id INTEGER PRIMARY KEY REFERENCES accounts(id))')
        c.executemany('INSERT INTO plaid_accounts VALUES(?)', memory.execute('SELECT DISTINCT local_id FROM plaid_accounts'))
        c.execute('CREATE TABLE plaid_removed(tx_id INTEGER PRIMARY KEY REFERENCES transactions(id))')
        c.executemany('INSERT INTO plaid_removed VALUES(?)', memory.execute('SELECT tx_id FROM plaid_removed'))
        c.execute('CREATE TABLE rm_stage(marker TEXT NOT NULL)')
        c.execute('INSERT INTO rm_stage VALUES(?)', (MARKER,))
        c.execute('CREATE TABLE rm_batch(id TEXT PRIMARY KEY, status TEXT NOT NULL, before_digest TEXT NOT NULL, after_digest TEXT NOT NULL, stats_json TEXT NOT NULL)')
        c.execute('CREATE TABLE rm_sources(batch_id TEXT NOT NULL REFERENCES rm_batch(id), line INTEGER NOT NULL, source_id TEXT NOT NULL, disposition TEXT NOT NULL, tx_id INTEGER, source_json TEXT NOT NULL, PRIMARY KEY(batch_id,line))')
        c.execute('CREATE TABLE rm_changes(batch_id TEXT NOT NULL REFERENCES rm_batch(id), tx_id INTEGER NOT NULL, before_json TEXT, after_json TEXT NOT NULL, PRIMARY KEY(batch_id,tx_id))')
        if fingerprint(c) != fingerprint(memory) or c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Staging snapshot differs from source')
        c.commit()
    except BaseException:
        c.rollback()
        raise


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def tx_row(c, txid):
    r = c.execute('SELECT * FROM transactions WHERE id=?', (txid,)).fetchone()
    return dict(r) if r is not None else None


def apply_stage(c, report, review, include_pairs=False, *, mapping=None, decisions=None):
    assert_stage(c)
    if triage(report) != review:
        raise ValueError('Review queue mismatch')
    approved = approved_decisions(report, review, mapping, decisions) if decisions is not None else None
    selected = selected_pairs(review, include_pairs, approved)
    manual = manual_decisions(review, decisions)
    c.execute('BEGIN IMMEDIATE')
    try:
        if c.execute('SELECT 1 FROM rm_batch').fetchone():
            raise ValueError('Staging database already used; create a fresh staging database')
        batch = digest([report, include_pairs, decisions])
        before = fingerprint(c)
        accounts = [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]
        n0, sum0 = c.execute('SELECT COUNT(*), COALESCE(SUM(amount),0) FROM transactions').fetchone()
        c.execute('INSERT INTO rm_batch VALUES(?,?,?,?,?)', (batch, 'pending', before, '', '{}'))
        if decisions is not None:
            c.execute('CREATE TABLE rm_decision_document(batch_id TEXT PRIMARY KEY REFERENCES rm_batch(id), document_json TEXT NOT NULL)')
            c.execute('INSERT INTO rm_decision_document VALUES(?,?)', (batch, dump(decisions)))
        stats = Counter(historical_insertions=0, exact_matches=0, exact_metadata_updates=0,
                        exact_metadata_unchanged=0, conditional_pairs=0, source_rows_preserved=0,
                        deferred_source_rows=0)
        added_sum = 0
        claimed = set()

        def source(p, disposition, txid=None):
            c.execute('INSERT INTO rm_sources VALUES(?,?,?,?,?,?)',
                      (batch, p['line'], p['source_id'], disposition, txid, dump(p)))
            stats['deferred_source_rows' if txid is None else 'source_rows_preserved'] += 1

        def change(txid, old):
            c.execute('INSERT INTO rm_changes VALUES(?,?,?,?)',
                      (batch, txid, dump(old) if old is not None else None, dump(tx_row(c, txid))))

        def insert(p):
            nonlocal added_sum
            txid = c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags,external_key) VALUES(?,?,?,?,?,?,?,?,?)',
                             (p['target_id'], p['posted'], p['merchant'], p['amount'],
                              *(p[k] for k in FIELDS), 'rm:' + digest([p['source_id'], p['line'], p]))).lastrowid
            change(txid, None)
            stats['historical_insertions'] += 1
            added_sum += p['amount']
            source(p, 'inserted', txid)
            return txid

        def exact(p):
            txid = p['proposed_match_id']
            old = tx_row(c, txid)
            if (txid in claimed or old is None or old['account_id'] != p['target_id']
                    or old['amount'] != p['amount'] or not (old['external_key'] or '').startswith('plaid:')
                    or c.execute('SELECT 1 FROM plaid_removed WHERE tx_id=?', (txid,)).fetchone()):
                raise ValueError('Exact match identity changed')
            claimed.add(txid)
            previous, new = tuple(old[k] for k in FIELDS), tuple(p[k] for k in FIELDS)
            if any(a != b and a != default for a,b,default in zip(previous,new,DEFAULTS)):
                raise ValueError('Existing metadata requires explicit review')
            if previous != new:
                c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?', (*new,txid))
                change(txid, old)
                stats['exact_metadata_updates'] += 1
            else:
                stats['exact_metadata_unchanged'] += 1
            stats['exact_matches'] += 1
            source(p, 'matched', txid)

        grouped = {line for g in review['groups'] for line in g['lines']}
        for p in report['rows']:
            if p['line'] in grouped:
                continue
            if p['status'] == 'historical_candidate':
                insert(p)
            elif p['status'] == 'exact_match':
                exact(p)
            else:
                raise ValueError('Unexpected ungrouped status')
        for group in review['groups']:
            key = str(group['lines'][0])
            if key in selected:
                a,b = group['rows']
                txid = insert(a)
                source(b, 'approved_alias' if decisions is not None else 'conditional_alias', txid)
                stats['conditional_pairs'] += 1
            elif key in manual:
                primary, aliases, deferred = manual[key]
                resolved = {}
                for p, candidate in primary:
                    if candidate is None:
                        txid = insert(p)
                    else:
                        txid = verify_manual_link(c, p, candidate)
                        if txid in claimed:
                            raise ValueError('Existing transaction already claimed')
                        claimed.add(txid)
                        source(p, 'manual_link_keep_folio', txid)
                    resolved[p['line']] = txid
                for p, line in aliases:
                    source(p, 'manual_duplicate', resolved[line])
                for p in deferred:
                    source(p, 'deferred')
                stats['manual_insertions'] += sum(candidate is None for p, candidate in primary)
                stats['manual_links'] += sum(candidate is not None for p, candidate in primary)
                stats['manual_duplicates'] += len(aliases)
            else:
                for p in group['rows']:
                    source(p, 'deferred')
        n1, sum1 = c.execute('SELECT COUNT(*), COALESCE(SUM(amount),0) FROM transactions').fetchone()
        coverage = c.execute('SELECT COUNT(*),COUNT(tx_id) FROM rm_sources WHERE batch_id=?', (batch,)).fetchone()
        invalid = c.execute('SELECT 1 FROM rm_sources s LEFT JOIN transactions t ON s.tx_id=t.id WHERE s.tx_id IS NOT NULL AND t.id IS NULL').fetchone()
        if (n1 != n0 + stats['historical_insertions'] or sum1 != sum0 + added_sum
                or accounts != [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]
                or tuple(coverage) != (len(report['rows']), stats['source_rows_preserved'])
                or stats['source_rows_preserved'] + stats['deferred_source_rows'] != len(report['rows'])
                or invalid or c.execute('PRAGMA foreign_key_check').fetchone()):
            raise ValueError('Staging validation failed')
        stats.update(account_count=len(accounts), transactions_before=n0, transactions_after=n1)
        result = dict(stats, count_check='PASS', signed_amount_check='PASS', account_balance_check='PASS', foreign_key_check='PASS', source_ledger_check='PASS')
        c.execute('UPDATE rm_batch SET status=?,after_digest=?,stats_json=? WHERE id=?', ('applied', fingerprint(c), dump(result), batch))
        c.commit()
        return result
    except BaseException:
        c.rollback()
        raise


def rollback_stage(c):
    assert_stage(c)
    c.execute('BEGIN IMMEDIATE')
    try:
        batch = c.execute('SELECT * FROM rm_batch').fetchone()
        if batch is None or batch['status'] != 'applied':
            raise ValueError('No applied staging migration')
        if fingerprint(c) != batch['after_digest']:
            raise ValueError('Staging data changed after import; refusing rollback')
        changes = c.execute('SELECT * FROM rm_changes WHERE batch_id=? ORDER BY tx_id DESC', (batch['id'],)).fetchall()
        removed = restored = 0
        for r in changes:
            if tx_row(c,r['tx_id']) != json.loads(r['after_json']):
                raise ValueError('Journal does not match current transaction')
            if r['before_json'] is None:
                c.execute('DELETE FROM transactions WHERE id=?', (r['tx_id'],))
                removed += 1
            else:
                old = json.loads(r['before_json'])
                c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?', (*(old[k] for k in FIELDS), r['tx_id']))
                restored += 1
        if fingerprint(c) != batch['before_digest'] or c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Rollback validation failed')
        c.execute('UPDATE rm_batch SET status=? WHERE id=?', ('rolled_back', batch['id']))
        c.commit()
        return {'historical_rows_removed': removed, 'metadata_rows_restored': restored,
                'transactions_after': c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],
                'rollback_check':'PASS', 'source_ledger_retained': True}
    except BaseException:
        c.rollback()
        raise


def private_path(name, exists=True):
    if Path(name).name != name or name in ('', '.', '..'):
        raise ValueError('Private filenames only')
    p = PRIVATE / name
    if p.is_symlink():
        raise ValueError('Symlinks are forbidden')
    if exists and (not p.is_file() or p.stat().st_mode & 0o077 or p.stat().st_nlink != 1):
        raise ValueError('Private regular file required')
    return p


def new_stage(path, memory, report, review, include_pairs=False, *, mapping=None, decisions=None):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        with closing(stage_connection(path)) as c:
            copy_stage(memory,c)
            result = apply_stage(c,report,review,include_pairs,mapping=mapping,decisions=decisions)
        return result
    except BaseException:
        # The newly created file belongs only to this run; SQLite has closed it.
        path.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    stage = sub.add_parser('stage')
    stage.add_argument('--csv', default='rocketmoney.csv')
    for flag in ('mapping','report','review','output'):
        stage.add_argument('--'+flag, required=True)
    selection = stage.add_mutually_exclusive_group()
    selection.add_argument('--include-strong-pairs', action='store_true', help='Hypothetical staging scenario only')
    selection.add_argument('--decisions', help='Saved Migration Center decisions; staging only')
    undo = sub.add_parser('rollback')
    undo.add_argument('--stage', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('Private imports directory required')
        if args.action == 'stage':
            def load(name): return json.loads(private_path(name).read_text(encoding='utf-8'))
            output = private_path(args.output, False)
            if not output.name.startswith('migration-stage-') or output.suffix != '.sqlite3':
                raise ValueError('Staging filename must be migration-stage-*.sqlite3')
            report, review, mapping = load(args.report), load(args.review), load(args.mapping)
            decisions = load(args.decisions) if args.decisions else None
            approved = approved_decisions(report,review,mapping,decisions) if args.decisions else None
            with closing(copy_to_memory(LIVE)) as memory:
                verified = validated_review(memory,private_path(args.csv),mapping,report,review)
                expected = rehearsal(memory,report,verified,args.include_strong_pairs,approved, manual=manual_decisions(verified, decisions))
                result = new_stage(output,memory,report,verified,args.include_strong_pairs,mapping=mapping,decisions=decisions)
                if any(result.get(k) != v for k,v in expected.items() if k != 'rollback_check'):
                    output.unlink()
                    raise ValueError('Persistent result differs from rehearsal')
            if approved is not None:
                result.update(approved_pairs_applied=len(approved),
                              recorded_decisions=len(decisions['decisions']),
                              recorded_manual_groups=len(manual_decisions(verified, decisions)),
                              recorded_decisions_deferred=len(decisions['decisions'])-len(approved)-len(manual_decisions(verified, decisions)))
            print(json.dumps(dict(mode='PERSISTENT_STAGE_ONLY', **result),indent=2))
            print('Staging database committed. Live database unchanged; no Plaid credentials copied.')
        else:
            p = private_path(args.stage)
            if not p.name.startswith('migration-stage-') or p.suffix != '.sqlite3' or p.samefile(LIVE):
                raise ValueError('Not a staging file')
            with closing(stage_connection(p)) as c:
                result = rollback_stage(c)
            print(json.dumps(dict(mode='STAGING_ROLLBACK_ONLY',**result),indent=2))
            print('Staging rollback committed. Live database unchanged.')
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        raise SystemExit('Staging operation failed. Check private input files, fresh preview, staging filename and unchanged staging data. No live writes.') from None


if __name__ == '__main__':
    main()
