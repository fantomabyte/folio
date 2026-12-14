"""Read-only Rocket Money migration planner. No Plaid calls or database writes."""
import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / 'data' / 'imports'
REQUIRED = {'Date', 'Account Name', 'Institution Name', 'Name', 'Amount', 'Category'}


def norm(value):
    return ' '.join(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', value).casefold()))


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def parse_csv(path):
    groups, records = {}, []
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not REQUIRED.issubset(reader.fieldnames or []) or len(set(reader.fieldnames or [])) != len(reader.fieldnames or []):
            raise ValueError('Missing or duplicate Rocket Money CSV headers')
        for r in reader:
            line = reader.line_num
            try:
                if None in r or any(r[k] is None for k in REQUIRED):
                    raise ValueError()
                def field(k): return (r.get(k) or '').strip()
                posted = date.fromisoformat(field('Date'))
                original = date.fromisoformat(field('Original Date') or field('Date'))
                amount = Decimal(field('Amount').replace(',', '')) * 100
                if not amount.is_finite() or amount != amount.to_integral_value() or abs(amount) > 100_000_000_000:
                    raise ValueError()
                institution, account, merchant = field('Institution Name'), field('Account Name'), field('Name')
                if not account or not merchant:
                    raise ValueError()
                number = re.sub(r'\.0+$', '', field('Account Number'))
                mask = re.sub(r'\D', '', number)[-4:].zfill(4) if re.search(r'\d', number) else ''
                kind = field('Account Type')
                key = digest([institution, account, number, kind])[:24]
                ignored = field('Ignored From').lower()
                tax = field('Tax Deductible')
                if ignored not in ('', 'budget', 'everything'):
                    raise ValueError()
                if tax.lower() not in ('', 'yes', 'no', 'true', 'false', '1', '0'):
                    raise ValueError()
                group = groups.setdefault(key, dict(source_id=key, institution=institution, account=account, mask=mask, account_type=kind, rows=0))
                group['rows'] += 1
                records.append(dict(line=line, source_id=key, posted=posted.isoformat(), original_date=original.isoformat(), amount=-int(amount), merchant=merchant, custom_name=field('Custom Name'), description=field('Description'), category=field('Category') or 'Uncategorized', note=r.get('Note') or '', ignored=ignored, tags=r.get('Transaction Tags') or '', tax_deductible=tax))
            except (ValueError, InvalidOperation, OverflowError, AttributeError, TypeError):
                raise ValueError(f'Invalid CSV data at line {line}; no migration performed') from None
    if not records:
        raise ValueError('CSV contains no transactions')
    return groups, records


def snapshot(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('Live database not found; refusing to create one')
    c = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA query_only=ON')
        c.execute('BEGIN')
        return read_snapshot(c)
    finally:
        c.close()


def read_snapshot(c):
    """Read accounts and transactions from an existing SQLite snapshot."""
    c.row_factory = sqlite3.Row
    accounts = [dict(r) for r in c.execute('SELECT a.id,a.name,a.institution,a.kind, EXISTS (SELECT 1 FROM plaid_accounts p WHERE p.local_id=a.id) AS connected FROM accounts a ORDER BY a.id')]
    txs = [dict(r) for r in c.execute('SELECT t.id,t.account_id,t.posted,t.merchant,t.amount,t.category,t.note,t.ignored,t.tags, t.external_key, EXISTS (SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id) AS removed FROM transactions t ORDER BY t.id')]
    return accounts, txs


def suggested(group, accounts):
    if not group['mask']:
        return []
    # Suggestions only: require institution and visible trailing mask to agree.
    return [a['id'] for a in accounts if a['connected'] and norm(a['institution']) == norm(group['institution']) and re.search(r'\u2022\s*'+re.escape(group['mask'])+r'$', a['name'])]


def mapping_template(groups, accounts):
    return {'sources': [dict(g, suggested_ids=suggested(g, accounts), target_id=None) for g in groups.values()], 'targets': accounts}


def validated_mapping(document, groups, accounts):
    ids = {a['id'] for a in accounts}
    result = {}
    aliases = {}
    for s in document['sources']:
        key, target = s['source_id'], s['target_id']
        if key not in groups or key in result or (target is not None and (type(target) is not int or target not in ids)):
            raise ValueError('Mapping contains an unknown or duplicate source or invalid target')
        alias = s.get('alias_approved', False)
        if type(alias) is not bool or (alias and target is None):
            raise ValueError('Invalid account alias approval')
        aliases[key] = alias
        result[key] = target
    if set(result) != set(groups):
        raise ValueError('Mapping does not cover this CSV; regenerate the template')
    mapped = defaultdict(list)
    for key, target in result.items():
        if target is not None:
            mapped[target].append(key)
    for target, keys in mapped.items():
        if sum(not aliases[key] for key in keys) != 1:
            raise ValueError('Each target requires exactly one primary source; explicitly approve secondary aliases')
        if len(keys) > 1:
            # Restrict aliases to the same institution and account name/type for now.
            identities = {tuple(norm(groups[k].get(f, '')) for f in
                                ('institution', 'account', 'account_type')) for k in keys}
            if len(identities) != 1:
                raise ValueError('Alias source institution, name or type differs; manual review required')
            target_account = next(a for a in accounts if a['id'] == target)
            if norm(target_account['institution']) != norm(groups[keys[0]]['institution']):
                raise ValueError('Alias institution differs from target institution')
    return result


def make_plan(records, accounts, txs, mapping):
    by_amount = defaultdict(list)
    earliest = {}
    connected = {a['id']: bool(a['connected']) for a in accounts}
    for t in txs:
        if t['removed']:
            continue
        day = date.fromisoformat(t['posted'])
        by_amount[t['account_id'], t['amount']].append((day, t))
        if (t['external_key'] or '').startswith('plaid:'):
            earliest[t['account_id']] = min(day, earliest.get(t['account_id'], day))
    duplicate = Counter((r['source_id'], r['posted'], r['original_date'], r['amount'], norm(r['merchant'])) for r in records)
    claimed = Counter()
    plan = []
    for r in records:
        target = mapping[r['source_id']]
        p = dict(r, target_id=target, status='unmapped', candidates=[])
        plan.append(p)
        if target is None:
            continue
        days = {date.fromisoformat(r['posted']), date.fromisoformat(r['original_date'])}
        names = {norm(r[k]) for k in ('merchant', 'custom_name', 'description') if norm(r[k])}
        exact = []
        for day, t in by_amount[target, r['amount']]:
            distance = min(abs((day-d).days) for d in days)
            if distance > 3:
                continue
            name_match = norm(t['merchant']) in names
            candidate = dict(id=t['id'], posted=t['posted'], merchant=t['merchant'], category=t['category'], note=t['note'], ignored=t['ignored'], tags=t['tags'], date_distance=distance, merchant_match=name_match)
            p['candidates'].append(candidate)
            claimed[t['id']] += 1
            if distance == 0 and name_match and (t['external_key'] or '').startswith('plaid:'):
                exact.append(t)
        key = (r['source_id'], r['posted'], r['original_date'], r['amount'], norm(r['merchant']))
        if duplicate[key] > 1:
            p['status'] = 'duplicate_source_review'
        elif len(exact) == 1 and len(p['candidates']) == 1:
            t = exact[0]
            p['proposed_match_id'] = t['id']
            p['status'] = 'exact_match'
            if any(t[k] != r[k] and t[k] not in ('', 'Uncategorized') for k in ('category', 'note', 'ignored', 'tags')):
                p['status'] = 'metadata_conflict_review'
        elif p['candidates']:
            p['status'] = 'ambiguous_review'
        elif connected.get(target) and target in earliest and max(days) < earliest[target] - timedelta(days=3):
            p['status'] = 'historical_candidate'
        else:
            p['status'] = 'unmatched_review'
    for p in plan:
        if any(claimed[t['id']] > 1 for t in p['candidates']):
            p['status'] = 'collision_review'
            p.pop('proposed_match_id', None)
    mark_alias_reviews(plan)
    return plan


def mark_alias_reviews(plan):
    """Keep every source row; block unattended import in overlapping alias history."""
    ranges = defaultdict(dict)
    by_day_amount = defaultdict(list)
    for p in plan:
        target = p['target_id']
        if target is None:
            continue
        days = {date.fromisoformat(p[k]) for k in ('posted', 'original_date')}
        r = ranges[target]
        source = p['source_id']
        lo, hi = r.get(source, (min(days), max(days)))
        r[source] = (min(lo, *days), max(hi, *days))
        for day in days:
            by_day_amount[target, p['amount'], day].append(p)
    for p in plan:
        target, source = p['target_id'], p['source_id']
        if target is None or len(ranges[target]) < 2:
            continue
        days = {date.fromisoformat(p[k]) for k in ('posted', 'original_date')}
        others = {k: v for k, v in ranges[target].items() if k != source}
        overlap = any(lo <= day <= hi for lo, hi in others.values() for day in days)
        candidates = {}
        for day in days:
            for offset in range(-3, 4):
                for other in by_day_amount[target, p['amount'], day + timedelta(days=offset)]:
                    if other['source_id'] == source:
                        continue
                    line = other['line']
                    distance = abs(offset)
                    if line in candidates and candidates[line]['date_distance'] <= distance:
                        continue
                    signature = (p['posted'] == other['posted'] and
                                 norm(p['description'] or p['merchant']) ==
                                 norm(other['description'] or other['merchant']))
                    candidates[line] = dict(line=line, source_id=other['source_id'],
                                            date_distance=distance, signature_match=signature)
        if candidates or overlap:
            p['pre_alias_status'] = p['status']
            p['alias_candidates'] = sorted(candidates.values(), key=lambda x: x['line'])
            p['status'] = 'alias_duplicate_review' if candidates else 'alias_overlap_review'
            p.pop('proposed_match_id', None)


def write_private(path, obj):
    # Never overwrite an existing review or mapping. No exports outside data/imports.
    with Path(path).open('x', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['map', 'preview'])
    parser.add_argument('--csv', default='rocketmoney.csv', help='Filename within data/imports')
    parser.add_argument('--mapping', default='account-map.json', help='Filename within data/imports')
    parser.add_argument('--report', default='migration-preview.json', help='New filename within data/imports')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        def private_file(name):
            if Path(name).name != name or name in ('', '.', '..'):
                raise ValueError('Use filenames only, within data/imports')
            p = PRIVATE / name
            if p.is_symlink():
                raise ValueError('Symlinks are not supported')
            return p
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('data/imports must be a private directory (chmod 700)')
        groups, records = parse_csv(private_file(args.csv))
        accounts, txs = snapshot(ROOT / 'data' / 'plaid-live.sqlite3')
        if args.action == 'map':
            write_private(private_file(args.mapping), mapping_template(groups, accounts))
            print(f'{len(records)} source transactions, {len(groups)} source accounts, {len(accounts)} Folio accounts.')
            print('Mapping template created. Review each source and set target_id explicitly, or leave null.')
        else:
            with private_file(args.mapping).open(encoding='utf-8') as f:
                mapping = validated_mapping(json.load(f), groups, accounts)
            plan = make_plan(records, accounts, txs, mapping)
            counts = dict(sorted(Counter(p['status'] for p in plan).items()))
            write_private(private_file(args.report), {'mode':'READ_ONLY_PREVIEW', 'summary':counts, 'rows':plan})
            print(json.dumps({'mode':'READ_ONLY_PREVIEW', 'source_transactions':len(records), 'mapped_accounts':sum(v is not None for v in mapping.values()), 'summary':counts}, indent=2))
            print('Private preview saved. No transactions or account balances changed.')
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as e:
        # Do not print raw CSV values, paths, or mapping contents.
        if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError):
            print(str(e))
        else:
            print('Migration preview failed: check input files, mapping format and output filename (must not exist).')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
