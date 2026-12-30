import test_planning as fixture
from test_planning import START, NEXT, m
import unittest
from datetime import date,timedelta

class CashTests(unittest.TestCase):
    setUp=fixture.PlanningTests.setUp
    url=fixture.PlanningTests.url
    plan_transfer=fixture.PlanningTests.plan_transfer
    bank_leg=fixture.PlanningTests.bank_leg
    insert=fixture.PlanningTests.insert
    get=fixture.PlanningTests.get
    def flow(self,asof=START):
        r=self.client.get('/api/cash-flow',params={'as_of':asof})
        r.raise_for_status()
        return r.json()
    def test_recurring_funding(self):
        due=(date.fromisoformat(START)+timedelta(days=2)).isoformat()
        v=dict(name='Yoga',kind='subscription',amount=-3500,account_id=2,next_due=due,cadence='annual',forecast=True)
        self.client.post('/api/finance/recurring',json=v).raise_for_status()
        self.assertEqual([(e['account'],e['amount']) for e in self.flow()['events']],[(2,-3500)])

    def test_buffer_and_window(self):
        self.assertEqual(self.client.put('/api/cash-flow/minimum/3',json={'cents':20}).status_code,404)
        self.assertEqual(self.client.put('/api/cash-flow/minimum/1',json={'cents':-1}).status_code,422)
        self.client.put('/api/cash-flow/minimum/1',json={'cents':10500}).raise_for_status()
        d=self.flow()
        self.assertEqual(d['accounts'][0]['minimum'],10500)
        self.assertEqual(d['payday'],NEXT)
        self.assertIsNone(self.flow(NEXT)['source'])
    def test_reconciliation(self):
        self.plan_transfer()
        self.assertEqual([e['amount'] for e in self.flow()['events']],[-2500,2500])
        self.bank_leg(1,-2500)
        self.assertEqual([e['amount'] for e in self.flow()['events']],[2500])
        self.bank_leg(2,2500)
        self.assertEqual(self.flow()['events'],[])
    def test_scheduled_bill_paid_once(self):
        due=(date.fromisoformat(START)+timedelta(days=3)).isoformat()
        with m.db() as c:
            c.execute("INSERT INTO bills(name,amount,due,cadence) VALUES('Water',2500,?,'annual')",(due,))
        self.client.post(self.url('/item'),json=dict(name='Water',kind='bill',account=1,amount=2500,confirmed=True)).raise_for_status()
        self.assertEqual([e['date'] for e in self.flow()['events']],[due])
        t=self.get()['tasks'][0]
        self.client.put(self.url('/task/'+t['key']),json=dict(complete=True,signature=t['signature'])).raise_for_status()
        self.assertEqual(self.flow()['events'],[])
