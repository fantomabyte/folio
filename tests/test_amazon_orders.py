import csv
import io
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
import app as m
import amazon_orders as a

OID='111-1111111-1111111'
OID2='111-1111111-1111112'
HEADERS=['Order ID','Order Date','Currency','Product Name','Order Status','Shipment Status','Ship Date','Total Amount','Original Quantity','Payment Method Type','Website','Carrier Name & Tracking Number','Shipping Address']

def export(*rows, old=False):
    headers=HEADERS.copy()
    if old:
        headers[7]='Total Owed';headers[8]='Quantity';headers[9]='Payment Instrument Type'
    f=io.StringIO();w=csv.writer(f);w.writerow(headers);w.writerows(rows);return f.getvalue()

def row(oid=OID,amount='19.99',title='Example charger',pay='Visa ending in 1234',ship='2026-01-02T01:00:00Z',status='Closed',currency='USD',tracking='ABC'):
    return [oid,'2026-01-01T10:00:00Z',currency,title,status,'Shipped',ship,amount,'1',pay,'Amazon.com',tracking,'PRIVATE ADDRESS']

class AmazonTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for name in ('DB','DEMO','LIVE','SANDBOX'):
            self.addCleanup(setattr,m,name,getattr(m,name))
        m.DB=Path(self.tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.client=TestClient(m.app)
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Card •1234','credit',-50000),(2,'Other •9876','credit',-10000)")
    def tx(self,amount=-1999,posted='2026-01-03',merchant='Amazon',account=1,note='existing note'):
        with m.db() as c:
            return c.execute("INSERT INTO transactions(account_id,posted,merchant,amount,note,category,tags) VALUES(?,?,?,?,?,'Shopping','keep')",(account,posted,merchant,amount,note)).lastrowid
    def preview(self,text):
        r=self.client.post('/api/amazon/import',json={'text':text});self.assertEqual(r.status_code,200,r.text);return r.json()
    def apply(self,text):
        p=self.preview(text);r=self.client.post('/api/amazon/import',json={'text':text,'confirm':True,'digest':p['digest']});self.assertEqual(r.status_code,200,r.text);return r.json()
    def test_legacy_and_current_aggregates(self):
        for old in (True,False):
            orders,skipped=a.parse_csv(export(row(amount='10.00'),row(amount='9.99',title='Example cable'),old=old))
            self.assertEqual(skipped,0);self.assertEqual(orders[0]['amount'],1999);self.assertEqual(orders[0]['eligible'],1);self.assertEqual(orders[0]['mask'],'1234');self.assertNotIn('PRIVATE ADDRESS',str(orders))
    def test_preview_no_writes_and_apply_idempotent(self):
        tid=self.tx();text=export(row());p=self.preview(text);self.assertEqual(p['proposed_matches'],1)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_orders').fetchone()[0],0);self.assertEqual(c.execute('SELECT note FROM transactions').fetchone()[0],'existing note')
        self.assertEqual(self.apply(text)['matched'],1);self.assertEqual(self.apply(text)['matched'],0)
        r=self.client.get('/api/transactions/page?q='+OID).json();self.assertEqual(r['total'],1);t=r['transactions'][0];self.assertEqual(t['id'],tid);self.assertEqual(t['amazon_order_id'],OID);self.assertEqual(t['note'],'existing note\nExample charger');self.assertEqual(t['category'],'Shopping');self.assertEqual(t['tags'],'keep');self.assertEqual(t['amount'],-1999)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM audit').fetchone()[0],1);self.assertEqual(c.execute('SELECT balance FROM accounts WHERE id=1').fetchone()[0],-50000)
    def test_collision_and_nonretail(self):
        self.tx();self.tx();self.tx(merchant='Amazon Prime');p=self.apply(export(row()));self.assertEqual(p['matched'],0);self.assertEqual(p['ambiguous'],1)
    def test_multiple_orders_same_transaction(self):
        self.tx();self.assertEqual(self.apply(export(row(),row(oid=OID2)))['matched'],0)
    def test_wrong_mask_and_refund(self):
        self.tx(account=2);self.tx(amount=1999);self.assertEqual(self.apply(export(row()))['matched'],0)
    def test_cancelled_foreign_split_rewards(self):
        self.tx();orders,skipped=a.parse_csv(export(row(status='Cancelled'),row(oid=OID2,currency='EUR')));self.assertFalse(orders);self.assertEqual(skipped,2)
        self.assertEqual(self.apply(export(row(pay='Visa + Rewards Points')))['matched'],0)
        orders,_=a.parse_csv(export(row(amount='10.00'),row(amount='9.99',tracking='DIFFERENT')));self.assertEqual(orders[0]['eligible'],0)
    def test_stale_preview(self):
        self.tx();text=export(row());p=self.preview(text);self.tx();r=self.client.post('/api/amazon/import',json={'text':text,'confirm':True,'digest':p['digest']});self.assertEqual(r.status_code,409)
    def test_future_sync_and_changed_order(self):
        self.assertEqual(self.apply(export(row()))['matched'],0);tid=self.tx()
        with m.db() as c:a.after_sync(c)
        self.assertEqual(self.client.get('/api/transactions/page').json()['transactions'][0]['amazon_order_id'],OID)
        with m.db() as c:c.execute('UPDATE transactions SET amount=-2000 WHERE id=?',(tid,));a.after_sync(c)
        self.assertTrue(self.client.get('/api/transactions/page').json()['transactions'][0]['amazon_order_stale'])
    def test_changed_order_blocked(self):
        self.apply(export(row()));p=self.apply(export(row(amount='20.00')));self.assertEqual(p['conflicting_orders'],1);self.tx()
        with m.db() as c:a.after_sync(c);self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_order_links').fetchone()[0],0)
    def test_invoice_requires_exact_amount_and_preserves_notes(self):
        tid=self.tx(amount=-31906);v={'order_id':OID,'ordered':'2026-01-01','amount':31900,'items':'Example camera and accessories'}
        self.assertEqual(self.client.post('/api/amazon/invoice/'+str(tid),json=v).status_code,422);v['amount']=31906
        self.assertEqual(self.client.post('/api/amazon/invoice/'+str(tid),json=v).status_code,200);self.assertEqual(self.client.post('/api/amazon/invoice/'+str(tid),json=v).status_code,409)
        t=self.client.get('/api/transactions/page').json()['transactions'][0];self.assertEqual(t['note'],'existing note\nExample camera and accessories');self.assertEqual(t['amazon_order_id'],OID)
    def test_unlink_preserves_notes_and_blocks_relink(self):
        tid=self.tx();self.apply(export(row()));self.assertEqual(self.client.post('/api/amazon/unlink/'+str(tid),json={}).status_code,200)
        with m.db() as c:a.after_sync(c);self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_order_links').fetchone()[0],0)
        t=self.client.get('/api/transactions/page').json()['transactions'][0];self.assertIsNone(t['amazon_order_id']);self.assertIn('Example charger',t['note'])
        self.assertEqual(self.apply(export(row()))['matched'],0)
    def test_live_requires_auth(self):
        m.LIVE=True
        self.assertEqual(self.client.post('/api/amazon/import',json={'text':export(row())}).status_code,401)
