import base64
import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as m
import gmail_orders as g
import amazon_orders as a

OID='111-1111111-1111111'
OID2='111-1111111-1111112'
LABEL='Label_42'
DATE='2026-01-05'
TEXT=f'Order # {OID}\nAll items in your order have shipped\nItem: Example charger\nAmount charged: $19.99\nOrder total: $19.99\nVisa ending in 1234\n'

def msg(text=TEXT,mid='abc',sender='shipment-tracking@amazon.com',auth='mx.google.com; dmarc=pass (p=REJECT) header.from=amazon.com',subject='Your Amazon order has shipped',labels=None):
    return dict(id=mid,labelIds=[LABEL] if labels is None else labels,internalDate=str(int(datetime(2026,1,5,tzinfo=timezone.utc).timestamp()*1000)),payload=dict(mimeType='text/plain',headers=[dict(name='From',value=sender),dict(name='Authentication-Results',value=auth),dict(name='Subject',value=subject)],body=dict(data=base64.urlsafe_b64encode(text.encode()).decode())))

class FakeGmail:
    label=LABEL
    def __init__(self,messages):self.messages=messages;self.calls=[]
    def page(self,query,cursor='',size=g.BATCH):
        self.calls.append((query,cursor,size));return {'messages':[{'id':k} for k in self.messages]}
    def message(self,mid):return self.messages[mid]

class GmailTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for name in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,name,getattr(m,name))
        m.DB=Path(self.tmp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False;m.init();self.client=TestClient(m.app)
        with m.db() as c:
            g.ensure_schema(c)
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Card •1234','credit',-50000),(2,'No mask','credit',-10000)")
    def tx(self,account=1,amount=-1999):
        with m.db() as c:return c.execute("INSERT INTO transactions(account_id,posted,merchant,amount,category,note,tags) VALUES(?,?,'Amazon',?,'Shopping','Keep note','Keep tag')",(account,DATE,amount)).lastrowid
    def enable(self):
        with m.db() as c:g.set_meta(c,'enabled','1')
    def stage(self,message):
        parsed,outcome=g.parse_message(message,LABEL)
        with m.db() as c:g.persist(c,message['id'],parsed,outcome);g.promote(c)
    def test_parser_strict(self):
        o,_=g.parse_message(msg(),LABEL);self.assertEqual(o['amount'],1999);self.assertEqual(o['eligible'],1);self.assertEqual(o['items'],'Example charger');self.assertEqual(o['mask'],'1234')
        for text in (TEXT.replace('Amount charged: $19.99\n',''),TEXT.replace('All items in your order have shipped','Some items shipped'),TEXT+'Gift card\n',TEXT.replace('Order total: $19.99','Order total: $20.00'),TEXT.replace('Visa ending in 1234','Visa')):
            o,_=g.parse_message(msg(text),LABEL);self.assertEqual(o['eligible'],0)
        for kw in ({'sender':'test@example.com'},{'auth':'mx.google.com; dmarc=fail header.from=amazon.com'},{'labels':[]},{'labels':[LABEL,'SPAM']}):self.assertIsNone(g.parse_message(msg(**kw),LABEL)[0])
    def test_preview_no_writes(self):
        x=FakeGmail({'abc':msg(),'def':msg(mid='def',sender='test@example.com')});r=g.preview(m.db,x);self.assertEqual(r['recognized'],1);self.assertEqual(r['high_confidence_messages'],1);self.assertEqual(r['skipped'],1)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM gmail_amazon_events').fetchone()[0],0)
    def test_sync_dedup_and_preserves_transaction(self):
        self.enable();tid=self.tx();x=FakeGmail({'abc':msg()});r=g.sync(m.db,m.init,x);self.assertEqual(r['processed'],1);self.assertEqual(r['matched'],1);self.assertTrue(r['history_complete']);self.assertEqual(g.sync(m.db,m.init,x)['matched'],0)
        with m.db() as c:
            row=c.execute('SELECT * FROM transactions WHERE id=?',(tid,)).fetchone();self.assertEqual(row['amount'],-1999);self.assertEqual(row['note'],'Keep note\nExample charger');self.assertEqual(row['tags'],'Keep tag');self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_orders').fetchone()[0],1)
    def test_review_only_and_card_mask(self):
        self.tx(account=2);self.stage(msg());self.stage(msg(TEXT.replace(OID,OID2).replace('Amount charged: $19.99\n',''),mid='def'))
        with m.db() as c:self.assertEqual(a.match(c)['matched'],0);self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_orders').fetchone()[0],1)
        self.assertEqual(g.status(m.db,False)['review_count'],2)
    def test_refund_blocks_promotion_and_preserves_existing(self):
        self.stage(msg(f'Order # {OID}',mid='refund',subject='Your Amazon refund'));self.stage(msg());
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM amazon_orders').fetchone()[0],0)
        self.stage(msg(TEXT.replace(OID,OID2),mid='second'))
        self.stage(msg(f'Order # {OID2}',mid='refund2',subject='Your Amazon refund'))
        with m.db() as c:self.assertEqual(c.execute('SELECT eligible FROM amazon_orders WHERE order_id=?',(OID2,)).fetchone()[0],0)
    def test_existing_csv_untouched(self):
        with m.db() as c:a.store(c,[dict(order_id=OID,ordered=DATE,shipped=DATE,amount=1599,items='Original item',mask='1234',eligible=1,source='export')])
        self.stage(msg());self.stage(msg(f'Order # {OID}',mid='refund',subject='Your Amazon refund'))
        with m.db() as c:
            row=c.execute('SELECT * FROM amazon_orders').fetchone();self.assertEqual(row['amount'],1599);self.assertEqual(row['eligible'],1);self.assertEqual(row['items'],'Original item')
    def test_ambiguous_review_order_blocks(self):
        self.tx();self.stage(msg());self.stage(msg(TEXT.replace(OID,OID2).replace('Amount charged: $19.99\n',''),mid='def'))
        with m.db() as c:self.assertEqual(a.match(c)['matched'],0)
    def test_label_rechecked_and_html_safe(self):
        h=f'<p>Order {OID}</p><a href="https://www.amazon.com/dp/B012345678">Example cable</a><a href="https://example.com/dp/B012345678">Private address</a><script>Item: SECRET</script>'
        message=msg();message['payload']['mimeType']='text/html';message['payload']['body']['data']=base64.urlsafe_b64encode(h.encode()).decode();o,_=g.parse_message(message,LABEL);self.assertEqual(o['items'],'Example cable');self.assertEqual(o['eligible'],0)
    def test_live_only_and_credentials_scope(self):
        self.assertEqual(self.client.post('/api/amazon/gmail/preview',json={}).status_code,409)
        self.assertEqual(self.client.post('/api/amazon/gmail/enable',json={'enabled':True,'confirm':True}).status_code,409)
        with self.assertRaises(g.GmailError):g.check_scope({'access_token':'fake','scope':g.SCOPE+' https://mail.google.com/'})
        m.LIVE=True;self.assertEqual(self.client.get('/api/amazon/gmail/status').status_code,401)
    def test_pagination_checkpoint(self):
        self.enable();x=FakeGmail({'abc':msg()});x.page=lambda *args,**kwargs:{'messages':[{'id':'abc'}],'nextPageToken':'next'}
        r=g.sync(m.db,m.init,x);self.assertFalse(r['history_complete'])
        with m.db() as c:self.assertEqual(g.get_meta(c,'cursor'),'next');self.assertEqual(g.get_meta(c,'recent_cursor'),'next')
        x.page=lambda *args,**kwargs:{'messages':[]}
        self.assertTrue(g.sync(m.db,m.init,x)['history_complete'])

if __name__=='__main__':unittest.main()
