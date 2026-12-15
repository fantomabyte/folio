import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as m
import gmail_orders as g
import operations_health as ops
import amazon_orders as a
from test_gmail_orders import msg, OID, OID2, LABEL, DATE, TEXT, FakeGmail


class Reliability(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for key in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,key,getattr(m,key))
        m.DB=Path(tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.client=TestClient(m.app)
        with m.db() as c:
            g.ensure_schema(c);c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Card •1234','credit',-50000)")
    def tx(self,merchant='Amazon',amount=-1999):
        with m.db() as c:return c.execute("INSERT INTO transactions(account_id,posted,merchant,amount,category,note,tags) VALUES(1,?,?,?,'Shopping','Preserve me','Existing')",(DATE,merchant,amount)).lastrowid
    def multipart(self,html,plain):
        x=msg(plain);p=x['payload'];p['parts']=[{'mimeType':'text/plain','body':p['body']},{'mimeType':'text/html','body':{'data':base64.urlsafe_b64encode(html.encode()).decode()}}];p['mimeType']='multipart/alternative';p.pop('body');return x
    def test_html_totals_and_product_tracking(self):
        html=f'<p>Order {OID}</p><table><tr><td>Grand total:</td><td>$19.99</td></tr></table><a href="https://www.amazon.com/gp/r.html?U=https%3A%2F%2Fwww.amazon.com%2Fdp%2FB012345678"><img alt="Test cable"></a>'
        o,_=g.parse_message(self.multipart(html,f'Order {OID}'),LABEL)
        self.assertEqual((o['amount'],o['items'],o['evidence'],o['eligible']),(1999,'Test cable','total',0))
        self.tx();r=g.preview(m.db,FakeGmail({'abc':self.multipart(html,f'Order {OID}')}));self.assertEqual((r['amount_messages'],r['item_messages'],r['probable_orders']),(1,1,1))
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM gmail_amazon_events').fetchone()[0],0)
    def test_combined_evidence_manual_only(self):
        tid=self.tx()
        x=msg(f'Order {OID}\nGrand total: $19.99',subject='Your Amazon order',mid='first')
        y=msg(f'Order {OID}\nItem: Example cable',mid='second')
        with m.db() as c:
            for v in (x,y):o,reason=g.parse_message(v,LABEL);g.persist(c,v['id'],o,reason)
            g.promote(c);r=g.review_suggestions(c)[0];self.assertEqual((r['confidence'],r['items'],r['candidates'][0]['id']),('probable','Example cable',tid));self.assertEqual(a.match(c)['matched'],0)
        self.assertEqual(self.client.post('/api/amazon/gmail/dismiss',json={'order_id':OID}).status_code,200)
        self.assertEqual(g.status(m.db,False)['suggestions'],[])
        self.assertEqual(self.client.post('/api/amazon/gmail/restore-dismissed',json={}).json()['restored'],1)
        self.assertEqual(self.client.post(f'/api/amazon/invoice/{tid}',json={'order_id':OID,'ordered':DATE,'amount':1999,'items':'Verified cable'}).status_code,200)
    def test_conflicts_and_multiple_orders_not_auto_linked(self):
        self.tx()
        with m.db() as c:
            for i,oid in enumerate((OID,OID2)):
                x=msg(f'Order {oid}\nGrand total: $19.99',mid=str(i));o,r=g.parse_message(x,LABEL);g.persist(c,x['id'],o,r)
            self.assertEqual({r['confidence'] for r in g.review_suggestions(c)},{'ambiguous'})
            x=msg(f'Order {OID}\nGrand total: $20.00',mid='conflict');o,r=g.parse_message(x,LABEL);g.persist(c,x['id'],o,r)
            self.assertEqual(next(r for r in g.review_suggestions(c) if r['order_id']==OID)['candidates'],[])
    def test_reprocess_previous_parser(self):
        with m.db() as c:
            c.execute('INSERT INTO gmail_amazon_events(message_key,event) VALUES(?,?)',(g.message_key('abc'),'missing_or_multiple_order_ids'))
            g.set_meta(c,'enabled','1');g.set_meta(c,'history_done','1');g.set_meta(c,'parser_version','1')
        x=FakeGmail({'abc':msg()});self.assertEqual(g.sync(m.db,m.init,x)['processed'],1)
        with m.db() as c:self.assertEqual(c.execute('SELECT version FROM gmail_amazon_parser').fetchone()[0],g.PARSER_VERSION)
        self.assertEqual(g.sync(m.db,m.init,x)['processed'],0)
    def selected(self,tid):return {'id':tid,'category':'Shopping','tags':'Existing','ignored':''}
    def test_bulk_atomic_preserves_notes_and_audit(self):
        first=self.tx();second=self.tx();data={'selected':[self.selected(first),self.selected(second)],'category':'Groceries','ignored':'budget'}
        bad={**data,'selected':[self.selected(first),{**self.selected(second),'tags':'stale'}]}
        self.assertEqual(self.client.post('/api/transactions/bulk',json=bad).status_code,409)
        with m.db() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM transactions WHERE category='Shopping'").fetchone()[0],2)
        self.assertEqual(self.client.post('/api/transactions/bulk',json=data).json()['changed'],2)
        with m.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM transactions WHERE note='Preserve me' AND amount=-1999 AND tags='Existing' AND ignored='budget'").fetchone()[0],2)
            aid=c.execute('SELECT id FROM audit WHERE tx_id=?',(first,)).fetchone()[0]
        self.assertEqual(self.client.post(f'/api/audit/{aid}/undo',json={}).status_code,200)
    def test_bulk_skips_split_and_removed(self):
        tid=self.tx()
        with m.db() as c:c.execute('INSERT INTO tx_splits VALUES(?,?,?)',(tid,-1999,'[]'))
        self.assertEqual(self.client.post('/api/transactions/bulk',json={'selected':[self.selected(tid)],'category':'Groceries'}).status_code,409)
        with m.db() as c:
            c.execute('DELETE FROM tx_splits');c.execute('INSERT INTO plaid_removed VALUES(?)',(tid,))
        self.assertEqual(self.client.post('/api/transactions/bulk',json={'selected':[self.selected(tid)],'category':'Groceries'}).status_code,409)
    def test_health_duplicate_review_and_history(self):
        self.tx();self.tx();self.tx('Other merchant')
        with m.db() as c:ops.record(c,'Gmail','ok')
        h=self.client.get('/api/health').json();self.assertTrue(h['database_ok']);self.assertEqual(h['duplicates'][0]['count'],2);self.assertEqual(h['history'][0]['source'],'Gmail');self.assertFalse(h['backup']['available'])
    def test_gmail_failure_backoff(self):
        with m.db() as c:g.set_meta(c,'enabled','1')
        with patch.object(g,'configured',return_value=True),patch.object(g,'client',side_effect=g.GmailError('Google rate limit; retry on a later sync.')):
            with self.assertRaises(g.GmailError):g.run(m.db,m.init,True)
            with m.db() as c:self.assertEqual(g.get_meta(c,'failures'),'1');self.assertTrue(g.get_meta(c,'retry_after'))
            with patch.object(g,'run') as run:g.background(m.db,m.init,True);run.assert_not_called()

if __name__=='__main__':unittest.main()
