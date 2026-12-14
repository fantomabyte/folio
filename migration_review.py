"""Group a private migration preview for review. Never writes to the database."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
from migration import PRIVATE, digest, norm, write_private

READY = {'historical_candidate', 'exact_match'}
METADATA = ('category', 'note', 'ignored', 'tags', 'tax_deductible', 'custom_name')


def triage(report):
    if report['mode'] != 'READ_ONLY_PREVIEW':
        raise ValueError('Expected a read-only preview')
    rows = report['rows']
    by_line = {p['line']: p for p in rows}
    if len(by_line) != len(rows) or dict(Counter(p['status'] for p in rows)) != report['summary']:
        raise ValueError('Preview counts or line identities do not agree')
    parent = {line: line for line in by_line}

    def root(line):
        while parent[line] != line:
            parent[line] = parent[parent[line]]
            line = parent[line]
        return line

    def link(a, b):
        if a not in parent or b not in parent:
            raise ValueError('Candidate line missing from preview')
        parent[root(b)] = root(a)

    same_source = {}
    same_plaid = {}
    for p in rows:
        line = p['line']
        key = (p['source_id'], p['posted'], p['original_date'], p['amount'], norm(p['merchant']))
        link(line, same_source.setdefault(key, line))
        for a in p.get('alias_candidates', []):
            link(line, a['line'])
        for c in p['candidates']:
            link(line, same_plaid.setdefault(c['id'], line))
    components = defaultdict(list)
    for p in rows:
        components[root(p['line'])].append(p)
    groups = []
    ready = Counter()
    for component in components.values():
        if len(component) == 1 and component[0]['status'] in READY:
            ready[component[0]['status']] += 1
            continue
        kind = 'manual_review'
        if len(component) == 2:
            a, b = component
            if (a['source_id'] != b['source_id'] and a['target_id'] is not None
                    and a['target_id'] == b['target_id']
                    and all(p['status'] == 'alias_duplicate_review'
                            and p.get('pre_alias_status') == 'historical_candidate'
                            and not p['candidates'] for p in component)
                    and all(len(p.get('alias_candidates', [])) == 1
                            and p['alias_candidates'][0]['signature_match'] for p in component)
                    and all(a[k] == b[k] for k in ('posted', 'original_date', 'amount', *METADATA))
                    and norm(a['merchant']) == norm(b['merchant'])
                    and norm(a['description']) == norm(b['description'])):
                kind = 'strong_alias_pair_proposal'
        lines = sorted(p['line'] for p in component)
        groups.append({'kind': kind, 'lines': lines,
                       'statuses': dict(Counter(p['status'] for p in component)),
                       'rows': sorted(component, key=lambda p: p['line'])})
    counts = Counter(g['kind'] for g in groups)
    row_counts = Counter()
    for g in groups:
        row_counts[g['kind']] += len(g['lines'])
    summary = {'source_transactions': len(rows),
               'ungrouped_proposals': dict(ready),
               'review_groups': dict(counts), 'review_rows': dict(row_counts),
               'proposed_redundant_rows_if_pairs_approved': counts['strong_alias_pair_proposal']}
    if sum(ready.values()) + sum(row_counts.values()) != len(rows):
        raise ValueError('Review coverage check failed')
    return {'mode': 'READ_ONLY_REVIEW', 'preview_digest': digest(report),
            'summary': summary, 'groups': sorted(groups, key=lambda g: g['lines'][0])}



def approved_decisions(report, review, mapping, document):
    """Validate a saved decision document against all three original inputs."""
    if triage(report) != review:
        raise ValueError('Review queue mismatch')
    expected = {'mode': 'REVIEW_DECISIONS_ONLY', 'preview_digest': digest(report),
                'review_digest': digest(review), 'mapping_digest': digest(mapping)}
    if (not isinstance(document, dict) or set(document) != {*expected, 'decisions'}
            or any(document[k] != v for k, v in expected.items())
            or not isinstance(document['decisions'], dict)):
        raise ValueError('Decision file does not match preview, review or mapping')
    groups = {str(g['lines'][0]): g for g in review['groups']}
    approved = set()
    for key, decision in document['decisions'].items():
        if key not in groups:
            raise ValueError('Invalid decision group')
        validate_decision(groups[key], decision)
        if decision['action'] == 'approve_pair':
            approved.add(key)
    return frozenset(approved)


def validate_decision(group, decision):
    if not isinstance(decision, dict):
        raise ValueError('Invalid decision')
    action, note = decision.get('action'), decision.get('note')
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError('Invalid review note')
    if action == 'resolve_rows':
        if set(decision) != {'action', 'note', 'rows'} or not note.strip():
            raise ValueError('Explicit row decisions require a review note')
        row_operations(group, decision['rows'])
        return
    if set(decision) != {'action', 'note'} or action not in ('approve_pair', 'keep_separate', 'defer'):
        raise ValueError('Invalid decision')
    if action == 'keep_separate' and not note.strip():
        raise ValueError('Keep separate requires a note')
    if action == 'approve_pair' and group['kind'] != 'strong_alias_pair_proposal':
        raise ValueError('Only strong pairs may be approved')


def row_operations(group, choices):
    """Validate explicit per-row choices. No implicit consolidation or deletion."""
    if group['kind'] not in ('manual_review', 'strong_alias_pair_proposal') or not isinstance(choices, dict):
        raise ValueError('Invalid row resolution group')
    rows = {str(p['line']): p for p in group['rows']}
    if set(choices) != set(rows):
        raise ValueError('Each source row requires an explicit disposition')
    claimed = set()
    primary, aliases, deferred = [], [], []
    for key, p in rows.items():
        choice = choices[key]
        if not isinstance(choice, str):
            raise ValueError('Invalid row disposition')
        if choice == 'defer':
            deferred.append(p)
            continue
        if p['target_id'] is None:
            raise ValueError('Unmapped records cannot be imported or linked')
        if choice == 'insert':
            primary.append((p, None))
        elif choice.startswith('link:'):
            matches = [t for t in p['candidates'] if str(t['id']) == choice[5:]]
            if len(matches) != 1 or matches[0]['id'] in claimed:
                raise ValueError('Select a distinct existing candidate for each primary row')
            claimed.add(matches[0]['id'])
            primary.append((p, matches[0]))
        elif choice.startswith('duplicate:'):
            other = rows.get(choice[10:])
            if other is None or other is p or other['target_id'] != p['target_id'] or other['amount'] != p['amount']:
                raise ValueError('Duplicate must reference another row with the same account and amount')
            if not ({p['posted'], p['original_date']} & {other['posted'], other['original_date']}):
                raise ValueError('Duplicate rows require a matching posted or original date')
            target_choice = choices[choice[10:]]
            if not isinstance(target_choice, str) or not (target_choice == 'insert' or target_choice.startswith('link:')):
                raise ValueError('Duplicate must refer directly to an inserted or linked primary row')
            aliases.append((p, other['line']))
        else:
            raise ValueError('Invalid row disposition')
    return primary, aliases, deferred


def manual_decisions(review, document):
    if document is None:
        return {}
    return {key: row_operations(g, document['decisions'][key]['rows'])
            for g in review['groups'] for key in [str(g['lines'][0])]
            if document['decisions'].get(key, {}).get('action') == 'resolve_rows'}


def verify_manual_link(c, p, candidate):
    """Revalidate identity and active Plaid status before linking, retaining Folio metadata."""
    txid = candidate['id']
    t = c.execute('SELECT account_id,amount,posted,merchant,external_key FROM transactions WHERE id=?', (txid,)).fetchone()
    if (t is None or tuple(t[:4]) != (p['target_id'], p['amount'], candidate['posted'], candidate['merchant'])
            or not (t[4] or '').startswith('plaid:')
            or c.execute('SELECT 1 FROM plaid_removed WHERE tx_id=?', (txid,)).fetchone()):
        raise ValueError('Manual link requires an unchanged active Plaid candidate')
    return txid


def selected_pairs(review, include_pairs=False, approved=None):
    strong = frozenset(str(g['lines'][0]) for g in review['groups']
                       if g['kind'] == 'strong_alias_pair_proposal')
    if approved is None:
        return strong if include_pairs else frozenset()
    if include_pairs or not set(approved) <= strong:
        raise ValueError('Invalid pair selection')
    return frozenset(approved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if PRIVATE.is_symlink() or not PRIVATE.is_dir() or PRIVATE.stat().st_mode & 0o077:
            raise ValueError('Private imports directory required')
        def private(name):
            if Path(name).name != name or name in ('', '.', '..') or (PRIVATE / name).is_symlink():
                raise ValueError('Private filenames only')
            return PRIVATE / name
        report = json.loads(private(args.report).read_text(encoding='utf-8'))
        result = triage(report)
        write_private(private(args.output), result)
        print(json.dumps(result['summary'], indent=2))
        print('Private review queue saved. No database changes or duplicate deletions.')
    except (ValueError, OSError, TypeError, KeyError):
        raise SystemExit('Review failed: check preview and private output filename (must not exist).') from None


if __name__ == '__main__':
    main()
