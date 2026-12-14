"""Rehearse Rocket Money migration in RAM only; never write to the live database."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3

from migration import (PRIVATE, ROOT, digest, make_plan, parse_csv,
                       read_snapshot, validated_mapping)
from migration_review import triage, selected_pairs, verify_manual_link

FIELDS = ('category', 'note', 'ignored', 'tags')
DEFAULTS = ('Uncategorized', '', '', '')


def copy_to_memory(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('Live database missing')
    source = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    memory = sqlite3.connect(':memory:')
    try:
        source.execute('PRAGMA query_only=ON')
        source.backup(memory)
        memory.execute('PRAGMA foreign_keys=ON')
        memory.execute('PRAGMA temp_store=MEMORY')
        memory.row_factory = sqlite3.Row
        return memory
    except BaseException:
        memory.close()
        raise
    finally:
        source.close()


def current_preview(c, csv_file, mapping):
    groups, records = parse_csv(csv_file)
    accounts, txs = read_snapshot(c)
    approved = validated_mapping(mapping, groups, accounts)
    rows = make_plan(records, accounts, txs, approved)
    return {'mode': 'READ_ONLY_PREVIEW',
            'summary': dict(sorted(Counter(p['status'] for p in rows).items())),
            'rows': rows}


def validated_review(c, csv_file, mapping, report, review):
    if current_preview(c, csv_file, mapping) != report:
        raise ValueError('Preview is stale: regenerate preview and review queue')
    expected = triage(report)
    if expected != review:
        raise ValueError('Review queue does not match preview: regenerate review queue')
    return expected


def rehearsal(c, report, review, include_pairs=False, approved=None, *, manual=None):
    if c.execute('PRAGMA database_list').fetchone()[2] != '':
        raise ValueError('Refusing rehearsal on a disk database')
    if triage(report) != review:
        raise ValueError('Review queue mismatch')
    selected = selected_pairs(review, include_pairs, approved)
    manual = manual or {}
    claimed = set()
    before = read_snapshot(c)
    balances = [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]
    before_count = len(before[1])
    before_sum = c.execute('SELECT COALESCE(SUM(amount),0) FROM transactions').fetchone()[0]
    grouped = {line for g in review['groups'] for line in g['lines']}
    singles = [p for p in report['rows'] if p['line'] not in grouped]
    stats = Counter({'historical_insertions': 0, 'exact_matches': 0,
                     'exact_metadata_updates': 0, 'exact_metadata_unchanged': 0,
                     'conditional_pairs': 0, 'source_rows_preserved': 0})
    inserted_sum = 0
    c.execute('SAVEPOINT rehearsal')
    try:
        c.execute('CREATE TABLE rehearsal_source(line INTEGER PRIMARY KEY, tx_id INTEGER NOT NULL REFERENCES transactions(id), source_json TEXT NOT NULL)')
        def preserve(p, txid):
            c.execute('INSERT INTO rehearsal_source VALUES(?,?,?)',
                      (p['line'], txid, json.dumps(p, ensure_ascii=False)))
            stats['source_rows_preserved'] += 1

        def insert(p):
            nonlocal inserted_sum
            txid = c.execute('INSERT INTO transactions(account_id,posted,merchant,amount,category,note,ignored,tags,external_key) VALUES(?,?,?,?,?,?,?,?,?)',
                             (p['target_id'], p['posted'], p['merchant'], p['amount'],
                              *(p[k] for k in FIELDS), 'rm-rehearsal:' + digest(p))).lastrowid
            stats['historical_insertions'] += 1
            inserted_sum += p['amount']
            preserve(p, txid)
            return txid

        for p in singles:
            if p['status'] == 'historical_candidate':
                insert(p)
            elif p['status'] == 'exact_match':
                txid = p['proposed_match_id']
                if txid in claimed:
                    raise ValueError('Existing transaction already claimed')
                claimed.add(txid)
                old = c.execute('SELECT * FROM transactions WHERE id=?', (txid,)).fetchone()
                if (old is None or old['account_id'] != p['target_id'] or old['amount'] != p['amount']
                        or not (old['external_key'] or '').startswith('plaid:')):
                    raise ValueError('Exact match identity changed')
                new = tuple(p[k] for k in FIELDS)
                previous = tuple(old[k] for k in FIELDS)
                if any(a != b and a != default for a,b,default in zip(previous,new,DEFAULTS)):
                    raise ValueError('Existing metadata requires explicit review')
                if previous != new:
                    c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?', (*new,txid))
                    stats['exact_metadata_updates'] += 1
                else:
                    stats['exact_metadata_unchanged'] += 1
                stats['exact_matches'] += 1
                preserve(p, txid)
            else:
                raise ValueError('Unexpected ungrouped status')
        for group in review['groups']:
            key = str(group['lines'][0])
            if key in selected:
                a, b = group['rows']
                txid = insert(a)
                preserve(b, txid)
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
                        preserve(p, txid)
                    resolved[p['line']] = txid
                for p, line in aliases:
                    preserve(p, resolved[line])
                stats['manual_insertions'] += sum(candidate is None for p, candidate in primary)
                stats['manual_links'] += sum(candidate is not None for p, candidate in primary)
                stats['manual_duplicates'] += len(aliases)
        stats['deferred_source_rows'] = len(report['rows']) - stats['source_rows_preserved']
        after_count, after_sum = c.execute('SELECT COUNT(*), COALESCE(SUM(amount),0) FROM transactions').fetchone()
        if (after_count != before_count + stats['historical_insertions'] or after_sum != before_sum + inserted_sum
                or balances != [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]
                or c.execute('PRAGMA foreign_key_check').fetchone() is not None):
            raise ValueError('Count, amount, balance or foreign key validation failed')
        if c.execute('SELECT COUNT(*) FROM rehearsal_source').fetchone()[0] != stats['source_rows_preserved']:
            raise ValueError('Source preservation check failed')
        stats['account_count'] = len(balances)
        stats['transactions_before'] = before_count
        stats['transactions_after'] = after_count
    finally:
        c.execute('ROLLBACK TO rehearsal')
        c.execute('RELEASE rehearsal')
    if (read_snapshot(c) != before or balances != [tuple(r) for r in c.execute('SELECT * FROM accounts ORDER BY id')]
            or c.execute("SELECT 1 FROM sqlite_master WHERE name='rehearsal_source'").fetchone()):
        raise ValueError('Rehearsal rollback validation failed')
    return dict(stats, count_check='PASS', signed_amount_check='PASS',
                account_balance_check='PASS', foreign_key_check='PASS', rollback_check='PASS')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', default='rocketmoney.csv')
    parser.add_argument('--mapping', required=True)
    parser.add_argument('--report', required=True)
    parser.add_argument('--review', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('Private imports directory required')
        def private(name):
            p = PRIVATE / name
            if Path(name).name != name or name in ('', '.', '..') or p.is_symlink() or not p.is_file() or p.stat().st_mode & 0o077:
                raise ValueError('Private input files required (chmod 600)')
            return p
        def load(name):
            return json.loads(private(name).read_text(encoding='utf-8'))
        report, review = load(args.report), load(args.review)
        c = copy_to_memory(ROOT / 'data' / 'plaid-live.sqlite3')
        try:
            verified = validated_review(c, private(args.csv), load(args.mapping), report, review)
            result = {'mode': 'IN_MEMORY_REHEARSAL_ONLY',
                      'conservative': rehearsal(c, report, verified),
                      'conditional_strong_pairs': rehearsal(c, report, verified, True)}
        finally:
            c.close()
        print(json.dumps(result, indent=2))
        print('Live database unchanged. Conditional pairs are not approved or committed.')
    except ValueError as e:
        if str(e) in ('Preview is stale: regenerate preview and review queue', 'Review queue does not match preview: regenerate review queue', 'Existing metadata requires explicit review'):
            raise SystemExit(str(e)) from None
        raise SystemExit('Rehearsal failed: validate private inputs and database; no live writes.') from None
    except (OSError, sqlite3.Error, KeyError, TypeError):
        raise SystemExit('Rehearsal failed: validate private inputs and database; no live writes.') from None


if __name__ == '__main__':
    main()
