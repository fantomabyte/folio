import tempfile
import unittest
from datetime import date,timedelta
from pathlib import Path
from fastapi.testclient import TestClient
import app as m
from workspace import overview_bounds
from finance import shift_month


class OverviewCalendarTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        for k in ('DB','DEMO','LIVE','SANDBOX'):self.addCleanup(setattr,m,k,getattr(m,k))
        m.DB=Path(temp.name)/'test.sqlite3';m.DEMO=m.LIVE=m.SANDBOX=False
        m.init();self.client=TestClient(m.app)
        with m.db() as c:
            c.execute("INSERT INTO accounts(id,name,kind,balance) VALUES(1,'Checking','cash',12345)")

    def test_fixed_period_boundaries(self):
        now=date(2026,1,15)
        expected={'current_month':(date(2026,1,1),date(2026,1,16)),
                  'last_month':(date(2025,12,1),date(2026,1,1)),
                  'last_3_months':(date(2025,10,1),date(2026,1,1)),
                  'last_6_months':(date(2025,7,1),date(2026,1,1)),
                  'last_year':(date(2025,1,1),date(2026,1,1)),
                  'current_year':(date(2026,1,1),date(2026,1,16))}
        for period,bounds in expected.items():self.assertEqual(overview_bounds(period,now),bounds)

    def test_overview_period_scope_and_current_balances(self):
        now=date.today();previous=shift_month(now.replace(day=1),-1)
        with m.db() as c:
            c.executemany('INSERT INTO transactions(account_id,posted,merchant,amount,category,ignored) VALUES(1,?,?,?,?,?)',[(now.isoformat(),'Current',-100,'Uncategorized',''),(previous.isoformat(),'Previous',-200,'Groceries',''),((now+timedelta(days=1)).isoformat(),'Future',-400,'Groceries',''),(now.isoformat(),'Transfer',-800,' SAVINGS TRANSFERS ',''),(now.isoformat(),'Excluded',-1600,'Groceries','budget')])
        current=self.client.get('/api/workspace').json();last=self.client.get('/api/workspace?period=last_month').json()
        self.assertEqual(current['summary']['expense'],100);self.assertEqual(last['summary']['expense'],200)
        self.assertEqual(current['summary']['uncategorized'],1);self.assertEqual(last['summary']['uncategorized'],0)
        self.assertEqual(last['summary']['net_worth'],12345);self.assertEqual(current['summary']['net_worth'],12345)
        self.assertEqual([t['merchant'] for t in last['transactions']],['Previous'])
        self.assertNotIn('Future',[t['merchant'] for t in current['transactions']])
        self.assertEqual(self.client.get('/api/workspace?period=invalid').status_code,422)
        self.assertEqual(self.client.get('/api/transactions/page').json()['total'],4)
        self.assertEqual(self.client.get('/api/transactions/page?transfers=true').json()['total'],5)

    def test_calendar_month_boundaries_paid_and_confirmed(self):
        with m.db() as c:
            c.execute("INSERT INTO bills(name,amount,due,cadence,paid) VALUES('Monthly',100,'2024-01-31','monthly',1),('Once',200,'2024-02-01','one-time',0),('Outside',300,'2024-03-01','one-time',0)")
            c.execute("INSERT INTO fm_recurring(name,amount,next_due,cadence,kind,forecast) VALUES('Income',500,'2024-02-01','biweekly','income',1),('Subscription',-200,'2024-02-20','monthly','subscription',0)")
        feb=self.client.get('/api/finance/calendar?month=2024-02').json()['events']
        self.assertEqual([(e['name'],e['date']) for e in feb],[('Income','2024-02-01'),('Once','2024-02-01'),('Income','2024-02-15'),('Subscription','2024-02-20'),('Income','2024-02-29'),('Monthly','2024-02-29')])
        jan=self.client.get('/api/finance/calendar?month=2024-01').json()['events'];self.assertTrue(jan[0]['paid']);self.assertFalse(jan[0]['forecast'])
        self.assertFalse(next(e for e in feb if e['name']=='Subscription')['forecast'])
        self.assertEqual(self.client.get('/api/finance/calendar?month=2024-13').status_code,422)
