import unittest
from collections import Counter
import migration_review as review
from test_migration import row, tx
import test_migration
import migration as m


def report(rows):
    return {'mode': 'READ_ONLY_PREVIEW', 'rows': rows,
            'summary': dict(Counter(p['status'] for p in rows))}


class ReviewTests(unittest.TestCase):
    def plan(self, rows):
        return m.make_plan(rows, test_migration.MigrationTests.accounts, [tx()], {'a': 1, 'b': 1})

    def pair(self, **kwargs):
        defaults = dict(line=3, source_id='b', posted='2020-01-01', original_date='2020-01-01')
        defaults.update(kwargs)
        return [row(posted='2020-01-01', original_date='2020-01-01'), row(**defaults)]

    def test_isolated_identical_historical_pair(self):
        result = review.triage(report(self.plan(self.pair())))
        self.assertEqual(result['summary']['review_groups'], {'strong_alias_pair_proposal': 1})
        self.assertEqual(result['summary']['proposed_redundant_rows_if_pairs_approved'], 1)
        self.assertEqual(len(result['groups'][0]['rows']), 2)

    def test_metadata_difference_blocks_pair(self):
        result = review.triage(report(self.plan(self.pair(note='keep this'))))
        self.assertEqual(result['summary']['review_groups'], {'manual_review': 1})

    def test_same_source_repeats_preserved(self):
        rows = self.pair(source_id='a')
        result = review.triage(report(self.plan(rows)))
        self.assertEqual(result['summary']['review_rows'], {'manual_review': 2})

    def test_multiple_candidates_block_pair(self):
        rows = self.pair() + [row(line=4, source_id='a', posted='2020-01-01', original_date='2020-01-01')]
        result = review.triage(report(self.plan(rows)))
        self.assertEqual(result['summary']['review_rows'], {'manual_review': 3})

    def test_live_collision_grouped(self):
        result = review.triage(report(self.plan([row(), row(line=3, source_id='b')])))
        self.assertEqual(result['summary']['review_rows'], {'manual_review': 2})

    def test_ungrouped_proposals(self):
        result = review.triage(report(self.plan([row()])))
        self.assertEqual(result['summary']['ungrouped_proposals'], {'exact_match': 1})
        self.assertEqual(result['groups'], [])

    def test_reject_inconsistent_counts(self):
        r = report(self.plan([row()]))
        r['summary'] = {}
        with self.assertRaises(ValueError):
            review.triage(r)
