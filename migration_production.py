"""Protected, one-time Rocket Money production import. No bank API calls."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import backup
from migration import PRIVATE, ROOT, digest
from migration_execution import (LIVE, fingerprint, new_stage, private_path,
                                 stage_connection, tx_row)
from migration_rehearsal import (FIELDS, copy_to_memory, rehearsal, validated_review)
from migration_review import approved_decisions, manual_decisions

LEDGER = ('rm_batch', 'rm_sources', 'rm_changes', 'rm_decision_document')
PROTECTED = ('accounts', 'plaid_items', 'plaid_accounts', 'plaid_removed',
             'plaid_sync_status', 'plaid_backfill_review', 'plaid_backfill_resolution',
             'audit', 'bills', 'meta')


def assert_live(c):
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not set(PROTECTED).issubset(names) or 'transactions' not in names:
        raise ValueError('Start updated Folio once, then stop it before importing')
    if any(n.startswith('rm_') for n in names) or c.execute("SELECT 1 FROM transactions WHERE substr(external_key,1,3)='rm:'").fetchone():
        raise ValueError('Existing migration detected; repeat production import refused')


def protected_state(c):
    return {name: sorted(tuple(r) for r in c.execute(f'SELECT * FROM {name}'))
            for name in PROTECTED}


def prepare(memory, csv_path, mapping, report, review, decisions):
    assert_live(memory)
    verified = validated_review(memory, csv_path, mapping, report, review)
    approved = approved_decisions(report, verified, mapping, decisions)
    expected = rehearsal(memory, report, verified, approved=approved,
                         manual=manual_decisions(verified, decisions))
    return expected, digest([fingerprint(memory), mapping, report, review, decisions, expected])


def transfer(c, stage, expected):
    """Copy only audited changes and source ledger inside caller's write transaction."""
    if not c.in_transaction:
        raise ValueError('Write transaction required')
    assert_live(c)
    batch = stage.execute('SELECT * FROM rm_batch').fetchone()
    if batch is None or batch['status'] != 'applied' or fingerprint(c) != batch['before_digest']:
        raise ValueError('Staging snapshot mismatch')
    stats = json.loads(batch['stats_json'])
    if any(stats.get(k) != v for k,v in expected.items() if k != 'rollback_check'):
        raise ValueError('Staging result differs from rehearsal')
    protected = protected_state(c)
    for r in stage.execute('SELECT * FROM rm_changes ORDER BY tx_id'):
        old = json.loads(r['before_json']) if r['before_json'] is not None else None
        new = json.loads(r['after_json'])
        if tx_row(c, r['tx_id']) != old or tx_row(stage, r['tx_id']) != new:
            raise ValueError('Transaction journal mismatch')
        if old is None:
            columns = ('id','account_id','posted','merchant','amount',*FIELDS,'external_key')
            c.execute('INSERT INTO transactions ('+','.join(columns)+') VALUES ('+','.join('?' for _ in columns)+')',
                      tuple(new[k] for k in columns))
        else:
            if any(old[k] != new[k] for k in old if k not in FIELDS):
                raise ValueError('Bank identity change refused')
            c.execute('UPDATE transactions SET category=?,note=?,ignored=?,tags=? WHERE id=?',
                      (*(new[k] for k in FIELDS),r['tx_id']))
    for name in LEDGER:
        schema = stage.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        if schema is None:
            raise ValueError('Missing migration ledger')
        c.execute(schema[0])
        rows = stage.execute(f'SELECT * FROM {name}')
        c.executemany(f'INSERT INTO {name} VALUES('+','.join('?' for _ in rows.description)+')', rows)
    if (fingerprint(c) != batch['after_digest'] or protected_state(c) != protected
            or c.execute('PRAGMA foreign_key_check').fetchone()
            or [tuple(r) for r in c.execute('PRAGMA integrity_check')] != [('ok',)]):
        raise ValueError('Production validation failed')
    return stats


def create_verified_backup(root, directory, password):
    directory = backup.outside_project(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.stat().st_mode & 0o077 or directory.stat().st_uid != os.getuid():
        raise ValueError('Owned private backup directory required')
    files = backup.snapshot(root)
    destination = directory / ('folio-pre-migration-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.folio-backup')
    backup.write_new(destination, backup.encrypt(files, password))
    recovered, _ = backup.decrypt(destination.read_bytes(), password)
    if recovered != files:
        raise ValueError('Backup verification mismatch')
    return destination


def apply(root, private, csv_path, mapping, report, review, decisions, confirmation, directory, password):
    live = backup.private_file(root / backup.FILES[2])
    if (root / 'data').is_symlink() or live.stat().st_nlink != 1:
        raise ValueError('Private live database required')
    with closing(stage_connection(live)) as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            # Separate read connection sees the committed snapshot while this lock excludes writers.
            with closing(copy_to_memory(live)) as memory:
                expected, token = prepare(memory, csv_path, mapping, report, review, decisions)
                if token != confirmation or fingerprint(c) != fingerprint(memory):
                    raise ValueError('Confirmation or snapshot changed; repeat plan')
                with tempfile.TemporaryDirectory(prefix='production-stage-', dir=private) as tmp:
                    path = Path(tmp) / 'stage.sqlite3'
                    new_stage(path, memory, report, review, mapping=mapping, decisions=decisions)
                    with closing(stage_connection(path)) as stage:
                        destination = create_verified_backup(root, directory, password)
                        print('Verified pre-migration backup:', destination, flush=True)
                        result = transfer(c, stage, expected)
                c.commit()
                return result, destination
        except BaseException:
            c.rollback()
            raise


def main():
    if (ROOT / 'data' / '.production-retired').exists():
        raise SystemExit('Production retired on this host; use the primary server.')
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('plan','apply'))
    p.add_argument('--csv', default='rocketmoney.csv')
    for name in ('mapping','report','review','decisions'):
        p.add_argument('--'+name, required=True)
    p.add_argument('--confirm')
    p.add_argument('--backup-directory', type=Path, default=Path.home()/'Backups'/'folio-encrypted')
    args = p.parse_args()
    try:
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('Private imports directory required')
        def load(name): return json.loads(private_path(name).read_text(encoding='utf-8'))
        inputs = (private_path(args.csv), load(args.mapping), load(args.report), load(args.review), load(args.decisions))
        if args.action == 'plan':
            with closing(copy_to_memory(LIVE)) as memory:
                expected, token = prepare(memory, *inputs)
            print(json.dumps(dict(mode='PRODUCTION_PLAN_ONLY', **expected, confirmation=token),indent=2))
            print('No live writes. Deferred source records will remain in the ledger, not in spending totals.')
        else:
            if not args.confirm:
                raise ValueError('Run plan first and supply its confirmation digest')
            password = getpass.getpass('Backup passphrase (16+ characters): ')
            if len(password)<16 or password != getpass.getpass('Confirm backup passphrase: '):
                raise ValueError('Backup passphrases invalid or different')
            if input('Folio stopped? Type IMPORT LIVE to commit approved records: ') != 'IMPORT LIVE':
                raise ValueError('Import canceled')
            result, _ = apply(ROOT, PRIVATE, *inputs, args.confirm, args.backup_directory, password)
            print(json.dumps(dict(mode='PRODUCTION_IMPORT_COMMITTED',**result),indent=2))
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as e:
        # Only print our fixed validation errors; other exceptions may contain private details.
        print('Production operation failed. Verify updated schema, private inputs, fresh plan, backup and exclusive access. No successful commit reported.')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
