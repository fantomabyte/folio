"""Local Amazon order enrichment. No network, Amazon credentials, or payment actions."""
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException
from pydantic import BaseModel, Field

ORDER_ID = re.compile(r'\d{3}-\d{7}-\d{7}\Z')
MERCHANT = re.compile(r'^(?:amazon(?:\.com)?|amzn)(?=\b|\d|_)', re.I)
NON_RETAIL = re.compile(r'\b(?:prime video|prime membership|prime subscription|amazon prime|amzn prime|amazon web services|aws|amazon pay|gift card|kindle|audible|music|fresh|whole foods)\b', re.I)
MAX_ROWS = 50000
MAX_NOTE = 12000
SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS amazon_orders(
        order_id TEXT PRIMARY KEY, ordered TEXT NOT NULL, shipped TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), items TEXT NOT NULL,
        mask TEXT NOT NULL, eligible INTEGER NOT NULL, source TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS amazon_order_links(
        order_id TEXT PRIMARY KEY REFERENCES amazon_orders(order_id),
        tx_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id),
        account_id INTEGER NOT NULL, posted TEXT NOT NULL, amount INTEGER NOT NULL,
        merchant TEXT NOT NULL, linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''',
)


def ensure_schema(c):
    # Execute separately, not executescript: never implicitly commit a caller's transaction.
    for sql in SCHEMA:
        c.execute(sql)


def exists(c):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='amazon_orders'").fetchone())


def retail(name):
    return bool(MERCHANT.match(name.strip()) and not NON_RETAIL.search(name))


def amount_cents(value):
    s = str(value).strip().replace(',', '').removeprefix('$')
    try:
        n = Decimal(s)
        if not n.is_finite() or n < 0 or n > 10000000 or n * 100 != (n * 100).to_integral_value():
            raise ValueError
        return int(n * 100)
    except (InvalidOperation, ValueError):
        raise ValueError('Invalid USD amount') from None


def day(value):
    return date.fromisoformat(str(value).strip()[:10]).isoformat()


def mask_of(value):
    # Keep only explicit four-digit suffixes; never persist the raw payment field.
    match = re.search(r'(?:ending\s+(?:in\s+)?|[\u2022*xX]{2,}\s*|\b(?:visa|mastercard|amex|discover)\s+)(\d{4})\s*$', value, re.I)
    return match.group(1) if match else ''


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff'), newline=''))
    headers = set(reader.fieldnames or [])
    required = {'Order ID', 'Order Date', 'Currency', 'Product Name', 'Order Status'}
    total = 'Total Amount' if 'Total Amount' in headers else 'Total Owed'
    if not required <= headers or total not in headers:
        raise ValueError('Use Amazon Order History.csv or Retail.OrderHistory.*.csv (not a payment or refund CSV).')
    groups = defaultdict(list)
    skipped = 0
    for index, r in enumerate(reader, 1):
        if index > MAX_ROWS:
            raise ValueError('Too many order rows; split the CSV by complete orders.')
        if None in r or any(r.get(k) is None for k in required | {total}):
            raise ValueError('Malformed order CSV row.')
        oid = r['Order ID'].strip()
        if not ORDER_ID.fullmatch(oid):
            skipped += 1
            continue
        groups[oid].append(r)
    orders = []
    for oid, group in sorted(groups.items()):
        # Do not partially aggregate canceled, foreign, invalid or mixed-status orders.
        try:
            if any(r['Currency'].strip().upper() != 'USD' or r['Order Status'].strip().lower() not in ('closed', 'shipped', 'completed', 'delivered') for r in group):
                raise ValueError
            if any(r.get('Website', 'Amazon.com').strip().lower() not in ('amazon.com', 'www.amazon.com') for r in group):
                raise ValueError
            dates = {day(r['Order Date']) for r in group}
            if len(dates) != 1:
                raise ValueError
            ship_dates = {day(r['Ship Date']) for r in group if re.match(r'\d{4}-\d{2}-\d{2}', r.get('Ship Date') or '')}
            ship_times = {r.get('Ship Date','').strip() for r in group}
            tracking = {r.get('Carrier Name & Tracking Number','').strip() for r in group}
            shipped = all(r.get('Shipment Status','').strip().lower() in ('shipped','delivered') for r in group)
            payment = [(r.get('Payment Method Type') or r.get('Payment Instrument Type') or '').strip() for r in group]
            masks = {mask_of(p) for p in payment} - {''}
            complex_payment = any(re.search(r'gift|reward|points|multiple|split', p, re.I) for p in payment) or len(set(payment)) > 1 or len(masks) > 1
            items = []
            for r in group:
                title = ' '.join(r['Product Name'].split())
                if not title or len(title) > 2000:
                    raise ValueError
                qty = (r.get('Original Quantity') or r.get('Quantity') or '1').strip()
                if not qty.isdigit() or not 1 <= int(qty) <= 10000:
                    raise ValueError
                items.append((qty + ' × ' if int(qty) != 1 else '') + title)
            items = '; '.join(items)
            amount = sum(amount_cents(r[total]) for r in group)
            if not amount or len(items) > MAX_NOTE:
                raise ValueError
            # Export totals are not proof of card settlement. Restrict automatic matches
            # to single-shipment, simple-payment orders with known ship date.
            eligible = shipped and len(ship_dates) == 1 and len(ship_times) == 1 and len(tracking) == 1 and not complex_payment and all(re.search(r'\b(?:visa|mastercard|amex|american express|discover|credit card|debit card)\b', p, re.I) for p in payment)
            orders.append(dict(order_id=oid, ordered=next(iter(dates)), shipped=min(ship_dates) if len(ship_dates)==1 else '', amount=amount, items=items, mask=next(iter(masks)) if len(masks)==1 else '', eligible=int(eligible), source='export'))
        except (ValueError, TypeError, AttributeError):
            skipped += len(group)
    return orders, skipped


FIELDS = ('order_id','ordered','shipped','amount','items','mask','eligible','source')


def store(c, orders):
    new = conflicts = 0
    for o in orders:
        old = c.execute('SELECT * FROM amazon_orders WHERE order_id=?', (o['order_id'],)).fetchone()
        if old:
            changed = any(old[k] != o[k] for k in FIELDS if k != 'eligible')
            if changed and old['source'] == 'export':
                c.execute('UPDATE amazon_orders SET eligible=0 WHERE order_id=?',(o['order_id'],))
            conflicts += int(changed)
            continue
        c.execute('INSERT INTO amazon_orders VALUES(?,?,?,?,?,?,?,?)', tuple(o[k] for k in FIELDS))
        new += 1
    return new, conflicts


def candidate_plan(c):
    orders = [dict(r) for r in c.execute('SELECT * FROM amazon_orders ORDER BY order_id')]
    links = {r[0]: r[1] for r in c.execute('SELECT order_id,tx_id FROM amazon_order_links')}
    used = set(links.values())
    by_amount = defaultdict(list)
    for r in c.execute('''SELECT t.*,a.name account_name FROM transactions t JOIN accounts a ON a.id=t.account_id
        WHERE t.amount<0 AND (lower(t.merchant) LIKE 'amazon%' OR lower(t.merchant) LIKE 'amzn%')
        AND NOT EXISTS(SELECT 1 FROM plaid_removed p WHERE p.tx_id=t.id)'''):
        if retail(r['merchant']):
            by_amount[-r['amount']].append(dict(r))
    candidates = {}
    inverse = defaultdict(list)
    for o in orders:
        dates = [date.fromisoformat(o['ordered'])]
        if o['shipped']:
            dates.append(date.fromisoformat(o['shipped']))
        matches = []
        for t in by_amount[o['amount']]:
            try:
                posted = date.fromisoformat(t['posted'])
            except ValueError:
                continue
            if not any(-1 <= (posted-d).days <= 7 for d in dates):
                continue
            suffix = re.search(r'\u2022(\d{4})$', t['account_name'])
            if o['mask'] and suffix and suffix.group(1) != o['mask']:
                continue
            if o['source']=='gmail' and (not o['mask'] or not suffix or suffix.group(1)!=o['mask']):
                continue
            if o['source']=='gmail' and c.execute("SELECT 1 FROM sqlite_master WHERE name='gmail_amazon_events'").fetchone():
                # Review-only emails with the same amount can also make a match ambiguous.
                if c.execute("""SELECT 1 FROM gmail_amazon_events WHERE order_id<>? AND amount=? AND day BETWEEN date(?,'-7 days') AND date(?,'+1 day') AND event IN ('order','shipment') AND (mask='' OR mask=?) LIMIT 1""",(o['order_id'],o['amount'],t['posted'],t['posted'],o['mask'])).fetchone():
                    continue
            matches.append(t)
            inverse[t['id']].append(o['order_id'])
        candidates[o['order_id']] = matches
    plan = []
    ambiguous = 0
    for o in orders:
        oid = o['order_id']
        if oid in links or not o['eligible']:
            continue
        ts = candidates[oid]
        if len(ts)==1 and len(inverse[ts[0]['id']])==1 and ts[0]['id'] not in used:
            plan.append((o, ts[0]))
        elif ts:
            ambiguous += 1
    return plan, ambiguous


def link(c, order, tx):
    note = tx['note'] or ''
    # Preserve existing user notes. Do not append an identical title twice.
    addition = order['items']
    updated = note if addition in note else (note + '\n' if note else '') + addition
    if len(updated) > MAX_NOTE:
        raise ValueError('Combined notes too long; use manual review.')
    old = {k: tx[k] for k in ('category','note','ignored','tags')}
    new = {**old, 'note': updated}
    if old != new:
        c.execute('UPDATE transactions SET note=? WHERE id=?', (updated,tx['id']))
        c.execute('INSERT INTO audit(tx_id,before_json,after_json) VALUES(?,?,?)', (tx['id'],json.dumps(old),json.dumps(new)))
    c.execute('INSERT INTO amazon_order_links(order_id,tx_id,account_id,posted,amount,merchant) VALUES(?,?,?,?,?,?)', (order['order_id'],tx['id'],tx['account_id'],tx['posted'],tx['amount'],tx['merchant']))


def match(c):
    plan, ambiguous = candidate_plan(c)
    done = 0
    for o,t in plan:
        if len(t['note'] or '') + len(o['items']) + 1 > MAX_NOTE:
            continue
        link(c,o,t)
        done += 1
    return {'matched':done,'ambiguous':ambiguous}


def after_sync(c):
    # No new schema or work for users who have never enabled the integration.
    if not exists(c) or not c.execute("SELECT 1 FROM amazon_orders WHERE eligible=1 LIMIT 1").fetchone():
        return
    # A local enrichment failure must never lose or block a bank sync.
    c.execute('SAVEPOINT amazon_enrichment')
    try:
        match(c)
    except (sqlite3.Error, ValueError):
        c.execute('ROLLBACK TO amazon_enrichment')
    finally:
        c.execute('RELEASE amazon_enrichment')


class OrderCSV(BaseModel):
    text: str = Field(max_length=12000000)
    confirm: bool = False
    digest: str = Field(default='',max_length=64)


class Invoice(BaseModel):
    order_id: str = Field(pattern=r'^\d{3}-\d{7}-\d{7}$')
    ordered: date
    amount: int = Field(gt=0,le=1000000000)
    items: str = Field(min_length=1,max_length=MAX_NOTE)


def preview(c, orders, skipped):
    new, conflicts = store(c, orders)
    plan, ambiguous = candidate_plan(c)
    digest = hashlib.sha256(json.dumps([orders,[(o['order_id'],t) for o,t in plan],new,conflicts,ambiguous],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {'orders':len(orders),'new_orders':new,'conflicting_orders':conflicts,'skipped_rows':skipped,'proposed_matches':len(plan),'ambiguous':ambiguous,'digest':digest}


def install(app,db,init):
    @app.post('/api/amazon/import')
    def order_import(v:OrderCSV):
        try:
            orders,skipped = parse_csv(v.text)
        except (ValueError,csv.Error) as e:
            raise HTTPException(422,str(e)) from None
        if not orders:
            raise HTTPException(422,'No supported shipped USD orders found.')
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            ensure_schema(c)
            c.execute('SAVEPOINT amazon_preview')
            result = preview(c,orders,skipped)
            if not v.confirm:
                c.execute('ROLLBACK TO amazon_preview')
                c.execute('RELEASE amazon_preview')
                return result
            if v.digest != result['digest']:
                raise HTTPException(409,'Order or bank data changed; preview again.')
            c.execute('RELEASE amazon_preview')
            result.update(match(c))
            return result

    @app.post('/api/amazon/unlink/{tx_id}')
    def unlink(tx_id:int):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            ensure_schema(c)
            row=c.execute('SELECT order_id FROM amazon_order_links WHERE tx_id=?',(tx_id,)).fetchone()
            if not row:
                raise HTTPException(404,'No linked order.')
            c.execute('DELETE FROM amazon_order_links WHERE tx_id=?',(tx_id,))
            c.execute('UPDATE amazon_orders SET eligible=0 WHERE order_id=?',(row[0],))
            # Leave notes as-is. They may contain later user edits. No automatic relink.
            return {'unlinked':True}

    @app.post('/api/amazon/invoice/{tx_id}')
    def invoice(tx_id:int,v:Invoice):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            ensure_schema(c)
            t=c.execute('SELECT * FROM transactions WHERE id=? AND NOT EXISTS(SELECT 1 FROM plaid_removed WHERE tx_id=?)',(tx_id,tx_id)).fetchone()
            if not t or not retail(t['merchant']) or t['amount'] != -v.amount:
                raise HTTPException(422,'Choose an Amazon retail charge with the exact invoice payment amount.')
            if not -1 <= (date.fromisoformat(t['posted'])-v.ordered).days <= 30:
                raise HTTPException(422,'Order date must be within 30 days before the bank posting (one-day time-zone allowance).')
            if c.execute('SELECT 1 FROM amazon_order_links WHERE tx_id=? OR order_id=?',(tx_id,v.order_id)).fetchone():
                raise HTTPException(409,'Order or transaction already linked.')
            items=' '.join(v.items.split())
            if not items:
                raise HTTPException(422,'Enter item descriptions.')
            o=dict(order_id=v.order_id,ordered=v.ordered.isoformat(),shipped='',amount=v.amount,items=items,mask='',eligible=0,source='invoice')
            # The user explicitly verified the actual card charge; invoice supersedes an unlinked export total.
            c.execute('DELETE FROM amazon_orders WHERE order_id=?',(v.order_id,))
            store(c,[o])
            try:
                link(c,o,dict(t))
            except ValueError as e:
                raise HTTPException(422,str(e)) from None
            return {'linked':True}
