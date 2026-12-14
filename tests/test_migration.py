import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
import migration as m


def row(**kw):
    return dict(dict(line=2, source_id='a', posted='2026-12-01', original_date='2026-12-01', merchant='Market', custom_name='', description='', amount=-1234, category='Groceries', note='', ignored='', tags='', tax_deductible=''), **kw)


def tx(**kw):
    return dict(dict(id=1, account_id=1, posted='2026-12-01', merchant='Market', amount=-1234, category='Uncategorized', note='', ignored='', tags='', external_key='plaid:i:t', removed=0), **kw)


class MigrationTests(unittest.TestCase):
    accounts = [{'id':1, 'name':'Checking •0123', 'institution':'Test Bank', 'connected':1}]
    def plan(self, rows, txs, mapping=None):
        return m.make_plan(rows, self.accounts, txs, mapping if mapping is not None else {'a':1})
    def test_exact_and_original_date(self):
        p = self.plan([row(posted='2026-12-02')], [tx()])[0]
        self.assertEqual((p['status'], p['proposed_match_id']), ('exact_match',1))
    def test_different_merchant_or_date_review(self):
        self.assertEqual(self.plan([row()], [tx(merchant='Other')])[0]['status'],'ambiguous_review')
        self.assertEqual(self.plan([row()], [tx(posted='2026-12-03')])[0]['status'],'ambiguous_review')
    def test_collision(self):
        p = self.plan([row(),row(line=3,merchant='Other')],[tx()])
        self.assertEqual([r['status'] for r in p],['collision_review']*2)
        self.assertNotIn('proposed_match_id',p[0])
    def test_conflict(self):
        self.assertEqual(self.plan([row()], [tx(note='Keep me')])[0]['status'],'metadata_conflict_review')
    def test_old_vs_overlap(self):
        self.assertEqual(self.plan([row(posted='2026-11-01',original_date='2026-11-01')],[tx()])[0]['status'],'historical_candidate')
        self.assertEqual(self.plan([row(amount=-999)], [tx()])[0]['status'],'unmatched_review')
        self.assertEqual(self.plan([row()], [tx(removed=1)])[0]['status'],'unmatched_review')
    def test_unmapped_and_manual(self):
        self.assertEqual(self.plan([row()],[tx()],{'a':None})[0]['status'],'unmapped')
        self.assertEqual(self.plan([row()],[tx(external_key=None)])[0]['status'],'ambiguous_review')
    def test_mapping_requires_explicit_approval(self):
        groups={'a':{'source_id':'a','institution':'Test Bank','mask':'0123'}}
        template=m.mapping_template(groups,self.accounts)
        self.assertEqual(template['sources'][0]['suggested_ids'],[1])
        self.assertEqual(m.validated_mapping(template,groups,self.accounts),{'a':None})
        template['sources'][0]['target_id']=99
        with self.assertRaises(ValueError): m.validated_mapping(template,groups,self.accounts)
    def test_parse_and_sign(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'input.csv'
            p.write_text('Date,Original Date,Account Type,Account Name,Account Number,Institution Name,Name,Custom Name,Amount,Description,Category,Note,Ignored From,Tax Deductible,Transaction Tags\n2026-12-01,2026-11-30,Cash,Checking,123.0,Test Bank,Market,Market custom,12.34,Market,Grocery,Some note,budget,Yes,tag\n',encoding='utf-8')
            g,r=m.parse_csv(p)
            self.assertEqual(next(iter(g.values()))['mask'],'0123')
            self.assertEqual((r[0]['amount'],r[0]['custom_name'],r[0]['ignored'],r[0]['tax_deductible']),(-1234,'Market custom','budget','Yes'))
            p.write_text(p.read_text().replace('12.34','not money'))
            with self.assertRaises(ValueError): m.parse_csv(p)
    def test_no_create_or_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'missing.sqlite3'
            with self.assertRaises(ValueError): m.snapshot(p)
            self.assertFalse(p.exists())
            m.write_private(p,{'test':1})
            with self.assertRaises(FileExistsError): m.write_private(p,{'test':2})
    def test_snapshot_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db.sqlite3'
            c=sqlite3.connect(p)
            c.executescript('CREATE TABLE accounts(id,name,institution,kind); CREATE TABLE plaid_accounts(local_id); CREATE TABLE transactions(id,account_id,posted,merchant,amount,category,note,ignored,tags,external_key); CREATE TABLE plaid_removed(tx_id); INSERT INTO accounts VALUES(1,"Checking","Bank","cash");')
            c.close()
            before=p.read_bytes(); a,t=m.snapshot(p)
            self.assertEqual(len(a),1);self.assertEqual(t,[]);self.assertEqual(before,p.read_bytes())

    def test_alias_requires_explicit_approval(self):
        groups = {k: dict(source_id=k, institution='Test Bank', account='Card', account_type='credit', mask='') for k in ('a','b')}
        doc = m.mapping_template(groups, self.accounts)
        for source in doc['sources']:
            source['target_id'] = 1
        with self.assertRaises(ValueError):
            m.validated_mapping(doc, groups, self.accounts)
        doc['sources'][1]['alias_approved'] = True
        self.assertEqual(m.validated_mapping(doc, groups, self.accounts), {'a':1,'b':1})
        groups['b']['account'] = 'Other Card'
        with self.assertRaises(ValueError):
            m.validated_mapping(doc, groups, self.accounts)

    def test_alias_duplicate_both_rows_blocked(self):
        p = self.plan([row(), row(line=3,source_id='b')], [tx()], {'a':1,'b':1})
        self.assertEqual([r['status'] for r in p], ['alias_duplicate_review']*2)
        self.assertEqual(p[0]['alias_candidates'][0]['line'],3)
        self.assertTrue(p[0]['alias_candidates'][0]['signature_match'])
        self.assertNotIn('proposed_match_id',p[0])
        self.assertEqual(p[0]['pre_alias_status'],'collision_review')

    def test_alias_near_date_different_name(self):
        p = self.plan([row(), row(line=3,source_id='b',merchant='Different',posted='2026-12-03',original_date='2026-12-03')], [], {'a':1,'b':1})
        self.assertEqual([r['status'] for r in p], ['alias_duplicate_review']*2)
        self.assertFalse(p[0]['alias_candidates'][0]['signature_match'])
        self.assertEqual(p[0]['alias_candidates'][0]['date_distance'],2)

    def test_alias_overlap_with_different_amount(self):
        p = self.plan([row(), row(line=3,source_id='b',amount=-555)], [], {'a':1,'b':1})
        self.assertEqual([r['status'] for r in p], ['alias_overlap_review']*2)
        self.assertEqual(p[0]['alias_candidates'], [])

    def test_alias_nonoverlap_keeps_history(self):
        p = self.plan([row(posted='2020-01-01',original_date='2020-01-01'), row(line=3,source_id='b',posted='2022-01-01',original_date='2022-01-01')], [tx()], {'a':1,'b':1})
        self.assertEqual([r['status'] for r in p], ['historical_candidate']*2)

    def test_separate_targets_not_aliases(self):
        p = self.plan([row(),row(line=3,source_id='b')], [], {'a':1,'b':2})
        self.assertTrue(all('alias_candidates' not in r for r in p))
