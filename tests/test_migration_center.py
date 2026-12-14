import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from migration import make_plan
from migration_review import triage
from migration_center import ReviewStore, create_app, read_json
from test_migration import row, tx
import test_migration
from test_migration_review import report


class CenterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'decisions.json'
        rows = [row(posted='2020-01-01',original_date='2020-01-01'),
                row(line=3,source_id='b',posted='2020-01-01',original_date='2020-01-01'),
                row(line=4,amount=-999)]
        self.report = report(make_plan(rows,test_migration.MigrationTests.accounts,[tx()],{'a':1,'b':1}))
        self.review = triage(self.report)
        self.mapping = {'sources':[{'source_id':s,'institution':'Bank','account':'Card','mask':s,'target_id':1} for s in ('a','b')],
                        'targets':[{'id':1,'name':'Card'}]}
        self.store = ReviewStore(self.report,self.review,self.mapping,self.path)
        self.client = TestClient(create_app(self.store,'secret',8770),base_url='http://127.0.0.1:8770',headers={'Authorization':'Basic cmV2aWV3OnNlY3JldA=='})
        self.headers = {'Origin':'http://127.0.0.1:8770'}

    def test_auth_and_host(self):
        anon = TestClient(create_app(self.store,'secret',8770),base_url='http://127.0.0.1:8770')
        self.assertEqual(anon.get('/api/overview').status_code,401)
        self.assertEqual(self.client.get('/api/overview',headers={'Host':'example.com'}).status_code,403)
        self.assertEqual(self.client.get('/api/overview').status_code,200)
        self.assertEqual(self.client.get('/').status_code,200)
        self.assertEqual(self.client.get('/assets/review.js').status_code,200)
        self.assertFalse(self.path.exists())

    def test_origin_required_for_writes(self):
        for headers in ({},{'Origin':'https://example.com'}):
            r=self.client.post('/api/groups/2',json={'action':'approve_pair','note':''},headers=headers)
            self.assertEqual(r.status_code,403)
        self.assertFalse(self.path.exists())

    def test_save_and_reopen(self):
        r=self.client.post('/api/groups/2',json={'action':'approve_pair','note':'Confirmed'},headers=self.headers)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['approved_pairs'],1)
        self.assertEqual(self.path.stat().st_mode & 0o077,0)
        reopened=ReviewStore(self.report,self.review,self.mapping,self.path)
        self.assertEqual(reopened.detail('2')['decision']['note'],'Confirmed')
        self.assertEqual(reopened.overview()['recorded'],1)
        self.assertEqual(self.client.get('/api/groups?state=unreviewed').json()['total'],1)

    def test_manual_group_cannot_be_merged(self):
        r=self.client.post('/api/groups/4',json={'action':'approve_pair','note':''},headers=self.headers)
        self.assertEqual(r.status_code,400)
        self.assertFalse(self.path.exists())

    def test_keep_separate_requires_note_and_clear(self):
        self.assertEqual(self.client.post('/api/groups/4',json={'action':'keep_separate','note':''},headers=self.headers).status_code,400)
        self.assertEqual(self.client.post('/api/groups/4',json={'action':'keep_separate','note':'Two purchases'},headers=self.headers).status_code,200)
        self.assertEqual(self.client.post('/api/groups/4',json={'action':'clear'},headers=self.headers).status_code,200)
        self.assertEqual(read_json(self.path)['decisions'],{})

    def test_bulk_explicit_and_preserves_decision(self):
        self.assertEqual(self.client.post('/api/approve-remaining-pairs',json={'confirmation':'YES'},headers=self.headers).status_code,400)
        self.store.save('2',{'action':'defer','note':'Check later'})
        r=self.client.post('/api/approve-remaining-pairs',json={'confirmation':'APPROVE REMAINING STRONG PAIRS'},headers=self.headers)
        self.assertEqual(r.json()['approved'],0)
        self.assertEqual(self.store.detail('2')['decision']['action'],'defer')
        self.store.clear('2')
        self.assertEqual(self.store.bulk_pairs(),1)
        self.assertNotIn('4',read_json(self.path)['decisions'])

    def test_reject_changed_review_or_mapping(self):
        self.store.save('2',{'action':'defer','note':''})
        changed=dict(self.mapping,targets=[{'id':1,'name':'Other'}])
        with self.assertRaises(ValueError):
            ReviewStore(self.report,self.review,changed,self.path)
        with self.assertRaises(ValueError):
            ReviewStore(self.report,dict(self.review,groups=[]),self.mapping,self.path)

    def test_detail_and_security_headers(self):
        r=self.client.get('/api/groups/2')
        self.assertEqual(r.json()['rows'][0]['source_account']['account'],'Card')
        self.assertEqual(r.headers['cache-control'],'no-store')
        self.assertIn("frame-ancestors 'none'",r.headers['content-security-policy'])
        self.assertEqual(self.client.get('/api/groups/999').status_code,404)
