"""Read-only Gmail ingestion. Raw messages and OAuth tokens never enter SQLite or logs."""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import threading
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit, unquote, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from fastapi import HTTPException
from pydantic import BaseModel
import amazon_orders as amazon

SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
API = 'https://gmail.googleapis.com/gmail/v1/users/me/'
LABEL = 'Folio-Amazon'
LOCK = threading.Lock()
PREVIEW_TOKEN = None
PREVIEW_DEADLINE = 0
MAX_RESPONSE = 8 * 1024 * 1024
BATCH = 20
PARSER_VERSION = 2
OID = re.compile(r'(?<!\d)\d{3}-\d{7}-\d{7}(?!\d)')
USD = r'\$\s*([0-9][0-9,]*\.\d{2})(?!\d)'
CARD = re.compile(r'\b(?:visa|mastercard|amex|american express|discover|credit card|debit card)\s*(?:ending\s+(?:in\s+)?|[x*\u2022]{2,}\s*)(\d{4})\b', re.I)
COMPLEX = re.compile(r'\b(?:gift card|rewards? points|split payment|partial shipment|part of your order|remaining items|multiple shipments|promotional balance|foreign currency)\b', re.I)

class GmailError(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

OPENER = build_opener(NoRedirect())

def request_json(url, *, form=None, token=None):
    headers = {'Accept':'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    body = urlencode(form).encode() if form is not None else None
    if body is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    try:
        with OPENER.open(Request(url, data=body, headers=headers), timeout=15) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise GmailError('Message or response exceeds size limit.')
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise GmailError('Unexpected Google response.')
            return value
    except HTTPError as exc:
        if exc.code in (400,401) and url == TOKEN_URL:
            raise GmailError('Google authorization rejected; reconnect Gmail.') from None
        if exc.code == 403:
            raise GmailError('Gmail access denied; check API and read-only authorization.') from None
        if exc.code == 429:
            raise GmailError('Google rate limit; retry on a later sync.') from None
        raise GmailError(f'Google request failed (HTTP {exc.code}).') from None
    except (URLError, OSError, ValueError):
        raise GmailError('Google connection or response failed.') from None


def credential_path():
    directory = os.getenv('CREDENTIALS_DIRECTORY')
    return Path(directory) / 'folio-gmail-oauth' if directory else None


def configured():
    p = credential_path()
    return bool(p and p.is_file())


def validate_credential(c):
    if not isinstance(c,dict) or set(c) != {'client_id','client_secret','refresh_token','scope'} or c.get('scope') != SCOPE or not all(isinstance(c[k],str) and 0<len(c[k])<8192 for k in c):
        raise GmailError('Invalid Gmail credential; authorize again.')
    return c


def check_scope(result):
    if set(result.get('scope',SCOPE).split()) != {SCOPE}:
        raise GmailError('Unexpected Google authorization scope; authorize read-only Gmail only.')
    if not isinstance(result.get('access_token'),str) or not result['access_token']:
        raise GmailError('Google did not return an access token.')
    return result['access_token']


class GmailClient:
    def __init__(self, cred, label_name=LABEL):
        cred = validate_credential(cred)
        result = request_json(TOKEN_URL, form={**{k:cred[k] for k in ('client_id','client_secret','refresh_token')},'grant_type':'refresh_token'})
        self.token = check_scope(result)
        if result.get('refresh_token') and result['refresh_token'] != cred['refresh_token']:
            raise GmailError('Google rotated the credential; reconnect Gmail.')
        labels = self.get('labels').get('labels',[])
        found = [x['id'] for x in labels if x.get('name') == label_name and x.get('type') == 'user']
        if len(found) != 1:
            raise GmailError('Requested Gmail label was not found.')
        self.label = found[0]

    def get(self, path, **params):
        return request_json(API+path+('?' + urlencode(params) if params else ''),token=self.token)

    def page(self, query, cursor='', size=BATCH):
        params = dict(labelIds=self.label,q=query,maxResults=size,includeSpamTrash='false',fields='messages(id),nextPageToken')
        if cursor:
            params['pageToken'] = cursor
        return self.get('messages', **params)

    def message(self, mid):
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',mid):
            raise GmailError('Unexpected Gmail message identifier.')
        return self.get('messages/'+mid,format='full',fields='id,labelIds,internalDate,payload')


def client():
    p = credential_path()
    if not configured():
        raise GmailError('Gmail credential is not installed.')
    try:
        return GmailClient(json.loads(p.read_text()))
    except (OSError, ValueError):
        raise GmailError('Gmail credential could not be read.') from None


class ProductHTML(HTMLParser):
    """Read visible text and explicit Amazon product links, never follow URLs."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text=[]; self.products=[]; self.anchor=None; self.hidden=0
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','head'):
            self.hidden+=1
        if self.hidden:return
        if tag in ('br','p','div','tr','td','li','h1','h2','h3'):
            self.text.append('\n')
        if tag=='a':
            self.anchor=None
            try:
                u=urlsplit(dict(attrs).get('href',''))
                if u.scheme=='https' and u.hostname in ('amazon.com','www.amazon.com'):
                    # Some templates wrap direct product links in Amazon tracking URLs.
                    # Inspect only embedded URLs locally; never follow redirects or load images.
                    candidates=[u]
                    if u.path in ('/gp/r.html','/gp/redirect.html'):
                        for key in ('U','url','redirect'):
                            for value in parse_qs(u.query).get(key,[])[:1]:
                                candidates.append(urlsplit(value))
                    if any(v.scheme=='https' and v.hostname in ('amazon.com','www.amazon.com') and re.search(r'/(?:dp|gp/product)/[A-Z0-9]{10}(?:/|$)',unquote(v.path),re.I) for v in candidates):self.anchor=[]
            except ValueError:pass
        if tag=='img' and self.anchor is not None:
            alt=dict(attrs).get('alt','').strip()
            if alt and not re.match(r'^(?:product image|image|amazon|item|photo)$',alt,re.I):self.anchor.append(alt+' ')
    def handle_endtag(self,tag):
        if tag in ('script','style','head'):
            self.hidden=max(0,self.hidden-1)
        if self.hidden:return
        if tag=='a' and self.anchor is not None:
            self.products.append(' '.join(''.join(self.anchor).split()));self.anchor=None
        if tag in ('p','div','tr','td','li','h1','h2','h3'):self.text.append('\n')
    def handle_data(self,data):
        if not self.hidden:
            self.text.append(data)
            if self.anchor is not None:self.anchor.append(data)


def bodies(part):
    if part.get('filename'):return
    content_type=part.get('mimeType','')
    data=part.get('body',{}).get('data')
    if content_type in ('text/plain','text/html') and isinstance(data,str) and len(data)<2_000_000:
        try:
            yield content_type,base64.urlsafe_b64decode(data+'='*(-len(data)%4)).decode('utf-8',errors='replace')
        except (ValueError, UnicodeError):pass
    for child in part.get('parts',[]):
        yield from bodies(child)


def parse_message(message, label):
    """Only direct, authenticated Amazon US messages. Missing facts remain unknown."""
    if label not in message.get('labelIds',[]) or {'SPAM','TRASH'} & set(message.get('labelIds',[])):
        return None,'label_changed'
    payload=message.get('payload',{})
    headers={}
    for h in payload.get('headers',[]):
        headers.setdefault(h.get('name','').lower(),h.get('value',''))
    sender=parseaddr(headers.get('from',''))[1].lower()
    auth=headers.get('authentication-results','')
    # The first Google-added authentication result must explicitly pass DMARC for amazon.com.
    if not re.fullmatch(r'[^@\s]+@amazon\.com',sender) or not re.match(r'^mx\.google\.com\s*;',auth,re.I) or not re.search(r'\bdmarc=pass\b[^;]*\bheader\.from=amazon\.com(?=\s|;|$)',auth,re.I):
        return None,'unverified_sender'
    subject=headers.get('subject','')
    kind='refund' if re.search(r'\brefund|return(ed)?\b',subject,re.I) else 'cancelled' if re.search(r'\bcancel',subject,re.I) else 'shipment' if re.search(r'\bshipp|\bshipment|\bdelivered',subject,re.I) else 'order' if re.search(r'\border',subject,re.I) else ''
    if not kind:return None,'unsupported_subject'
    plain=[]; html=[]; titles=[]
    for mime,body in bodies(payload):
        if mime=='text/plain':plain.append(body)
        else:
            parser=ProductHTML();parser.feed(body);html.append(''.join(parser.text));titles.extend(parser.products)
    text='\n'.join(html + plain)
    combined=subject+'\n'+text
    ids=set(OID.findall(combined))
    # HTML sometimes provides the only explicit order ID.
    if not ids:ids=set(OID.findall('\n'.join(html)))
    if len(ids)!=1:return None,'missing_or_multiple_order_ids'
    try:
        received=datetime.fromtimestamp(int(message['internalDate'])/1000,timezone.utc).date().isoformat()
    except (KeyError,ValueError,TypeError,OverflowError,OSError):return None,'missing_date'
    # Extract only explicitly labeled item lines, or product link titles. Never keep whole message text.
    titles += re.findall(r'^\s*(?:Item|Product(?: name)?)\s*:\s*([^\r\n]{3,300})\s*$',text,re.I|re.M)
    titles=[t for t in dict.fromkeys(' '.join(t.split())[:300] for t in titles) if len(t)>=3 and not re.match(r'^(?:view|track|buy|order|see|shop|details|\$)',t,re.I)]
    items='; '.join(titles[:20])[:6000]
    def amounts(pattern):
        try:return {amazon.amount_cents(v) for v in re.findall(pattern,text,re.I|re.M)}
        except ValueError:return set()
    actual=amounts(r'^\s*(?:Amount charged|Total charged|Card charged)\s*:?\s*'+USD+r'\s*$')
    total=amounts(r'(?<![\w])(?:Order total|Grand total|Shipment total)\s*:?\s*'+USD+r'(?![\d.])')
    # Generic totals are review evidence only; never treat them as charged amounts.
    if not actual and not total:
        total=amounts(r'^\s*Total\s*:?\s*'+USD+r'\s*$')
    known=actual if len(actual)==1 else total if len(total)==1 and not actual else set()
    amount=next(iter(known)) if len(known)==1 else None
    masks=set(CARD.findall(text))
    mask=next(iter(masks)) if len(masks)==1 else ''
    whole=bool(re.search(r'\b(?:all (?:the )?items (?:in your order )?have shipped|your (?:entire|complete) order has shipped|all items in your order have been shipped)\b',text,re.I))
    # Never infer a settled card amount from an order total or a shipment email alone.
    eligible=bool(kind=='shipment' and whole and len(actual)==1 and amount and items and mask and not COMPLEX.search(text) and (not total or total==actual) and not re.search(r'\b(?:cancelled|canceled|refunded|EUR|GBP|CAD|AUD)\b',text,re.I))
    return {'order_id':next(iter(ids)),'event':kind,'day':received,'amount':amount,'items':items,'mask':mask,'eligible':int(eligible),'evidence':'charge' if len(actual)==1 else 'total' if amount else 'unknown'},'parsed'


def ensure_schema(c):
    amazon.ensure_schema(c)
    c.execute('''CREATE TABLE IF NOT EXISTS gmail_amazon_events(
        message_key TEXT PRIMARY KEY, order_id TEXT, event TEXT NOT NULL, day TEXT,
        amount INTEGER, items TEXT NOT NULL DEFAULT '', mask TEXT NOT NULL DEFAULT '', eligible INTEGER NOT NULL DEFAULT 0)''')
    c.execute('CREATE INDEX IF NOT EXISTS gmail_amazon_order_idx ON gmail_amazon_events(order_id)')
    # Separate metadata table keeps the original event schema compatible with code rollback.
    c.execute('CREATE TABLE IF NOT EXISTS gmail_amazon_parser(message_key TEXT PRIMARY KEY, version INTEGER NOT NULL, evidence TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS gmail_amazon_dismissed(order_id TEXT PRIMARY KEY)')
    c.execute('CREATE INDEX IF NOT EXISTS gmail_amazon_amount_day_idx ON gmail_amazon_events(amount,day)')


def get_meta(c,key,default=''):
    row=c.execute('SELECT value FROM meta WHERE key=?',('gmail_amazon_'+key,)).fetchone()
    return row[0] if row else default


def set_meta(c,key,value):
    c.execute('INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('gmail_amazon_'+key,str(value)))


def message_key(mid):return hashlib.sha256(mid.encode()).hexdigest()


def persist(c, mid, parsed, outcome):
    key=message_key(mid)
    previous=c.execute('SELECT * FROM gmail_amazon_events WHERE message_key=?',(key,)).fetchone()
    version=c.execute('SELECT version FROM gmail_amazon_parser WHERE message_key=?',(key,)).fetchone()
    if previous and version and version[0]>=PARSER_VERSION:return False
    if previous:
        # A failed reparse must not erase prior evidence (especially refund/cancellation flags).
        if not parsed or previous['event'] in ('refund','cancelled') or (previous['order_id'] and previous['order_id']!=parsed['order_id']):
            c.execute("INSERT INTO gmail_amazon_parser VALUES(?,?,'unknown') ON CONFLICT(message_key) DO UPDATE SET version=excluded.version",(key,PARSER_VERSION));return True
        c.execute('DELETE FROM gmail_amazon_events WHERE message_key=?',(key,))
    c.execute('INSERT INTO gmail_amazon_parser VALUES(?,?,?) ON CONFLICT(message_key) DO UPDATE SET version=excluded.version,evidence=excluded.evidence',(key,PARSER_VERSION,parsed.get('evidence','unknown') if parsed else 'unknown'))
    if not parsed:
        c.execute('INSERT INTO gmail_amazon_events(message_key,event) VALUES(?,?)',(key,outcome));return True
    o=parsed;oid=o['order_id']
    c.execute('INSERT INTO gmail_amazon_events(message_key,order_id,event,day,amount,items,mask,eligible) VALUES(?,?,?,?,?,?,?,?)',(key,oid,o['event'],o['day'],o['amount'],o['items'],o['mask'],o['eligible']))
    existing=c.execute('SELECT * FROM amazon_orders WHERE order_id=?',(oid,)).fetchone()
    blocked=c.execute("SELECT 1 FROM gmail_amazon_events WHERE order_id=? AND event IN ('refund','cancelled')",(oid,)).fetchone()
    conflicts=c.execute("SELECT COUNT(DISTINCT CASE WHEN amount>0 THEN amount END),COUNT(DISTINCT NULLIF(mask,'')) FROM gmail_amazon_events WHERE order_id=?",(oid,)).fetchone()
    if existing:
        # Never overwrite CSV/manual records or re-enable manually unlinked orders.
        if existing['source']=='gmail' and (blocked or max(conflicts)>1 or (previous and previous['eligible'] and not o['eligible']) or (o['eligible'] and (existing['amount']!=o['amount'] or existing['mask']!=o['mask'] or existing['items']!=o['items']))):
            c.execute('UPDATE amazon_orders SET eligible=0 WHERE order_id=?',(oid,))
        return True
    return True

def promote(c):
    # Finish collecting the bounded batch before exposing any new orders to the bank matcher.
    candidates=c.execute("""SELECT e.* FROM gmail_amazon_events e WHERE e.eligible=1
        AND NOT EXISTS(SELECT 1 FROM amazon_orders a WHERE a.order_id=e.order_id)
        AND NOT EXISTS(SELECT 1 FROM gmail_amazon_dismissed d WHERE d.order_id=e.order_id)
        AND NOT EXISTS(SELECT 1 FROM gmail_amazon_events x WHERE x.order_id=e.order_id AND (x.event IN ('refund','cancelled') OR (x.amount>0 AND x.amount<>e.amount) OR (x.mask<>'' AND x.mask<>e.mask) OR (x.eligible=1 AND x.items<>e.items)))
        ORDER BY e.day DESC,e.message_key""").fetchall()
    seen=set()
    for o in candidates:
        if o['order_id'] in seen:continue
        seen.add(o['order_id'])
        # Shipment receipt date is the matching anchor, not a verified order date.
        order=dict(order_id=o['order_id'],ordered=o['day'],shipped=o['day'],amount=o['amount'],items=o['items'],mask=o['mask'],eligible=1,source='gmail')
        amazon.store(c,[order])


def proposals(c, events):
    """Group evidence by order; exact USD amount/date candidates are suggestions, not proof."""
    groups={}
    for e in events:
        if e['order_id']:groups.setdefault(e['order_id'],[]).append(dict(e))
    used=set(r[0] for r in c.execute('SELECT tx_id FROM amazon_order_links')) if amazon.exists(c) else set()
    linked=set(r[0] for r in c.execute('SELECT order_id FROM amazon_order_links')) if amazon.exists(c) else set()
    result=[]
    for oid, group in groups.items():
        if oid in linked:continue
        amounts={e['amount'] for e in group if e['amount'] and e['event'] in ('order','shipment')}
        blocked=any(e['event'] in ('refund','cancelled') for e in group)
        items='; '.join(dict.fromkeys(e['items'] for e in group if e['items']))[:6000]
        dates=[e['day'] for e in group if e['day'] and e['event'] in ('order','shipment')]
        matches=[]
        if not blocked and len(amounts)==1 and dates:
            amount=next(iter(amounts));low=(date.fromisoformat(min(dates))-timedelta(days=1)).isoformat();high=(date.fromisoformat(max(dates))+timedelta(days=7)).isoformat()
            masks={e['mask'] for e in group if e['mask']}
            for t in c.execute("""SELECT t.id,t.posted,t.merchant,t.amount,a.name account_name FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.amount=? AND t.posted BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM plaid_removed r WHERE r.tx_id=t.id) AND (lower(trim(t.merchant)) LIKE 'amazon%' OR lower(trim(t.merchant)) LIKE 'amzn%') ORDER BY t.posted,t.id""",(-amount,low,high)):
                suffix=re.search(r'\u2022(\d{4})$',t['account_name'])
                if t['id'] not in used and amazon.retail(t['merchant']) and any(-1 <= (date.fromisoformat(t['posted'])-date.fromisoformat(d)).days <= 7 for d in dates) and (not masks or (len(masks)==1 and suffix and suffix.group(1) in masks)):matches.append(dict(t))
        result.append({'order_id':oid,'day':min(dates) if dates else max(e['day'] or '' for e in group),'items':items,'amounts':sorted(amounts),'blocked':blocked,'candidates':matches[:20],'candidate_count':len(matches),'confidence':'probable' if len(matches)==1 else 'ambiguous' if matches else 'review'})
    counts={}
    for r in result:
        for t in r['candidates']:counts[t['id']]=counts.get(t['id'],0)+1
    for r in result:
        if any(counts[t['id']]>1 for t in r['candidates']):r['confidence']='ambiguous'
    return result


def review_suggestions(c):
    ids=[r[0] for r in c.execute("""SELECT e.order_id FROM gmail_amazon_events e WHERE e.order_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM gmail_amazon_dismissed d WHERE d.order_id=e.order_id) AND NOT EXISTS(SELECT 1 FROM amazon_order_links l WHERE l.order_id=e.order_id) GROUP BY e.order_id ORDER BY MAX(e.day) DESC LIMIT 50""")]
    if not ids:return []
    events=c.execute('SELECT * FROM gmail_amazon_events WHERE order_id IN ('+','.join('?' for _ in ids)+')',ids).fetchall()
    return sorted(proposals(c,events),key=lambda r:r['day'],reverse=True)


def preview(db, gmail):
    result={'scanned':0,'recognized':0,'new_order_ids':0,'high_confidence_messages':0,'review_only':0,'skipped':0}
    seen=set(); parsed_events=[]
    for row in gmail.page('newer_than:30d',size=BATCH).get('messages',[]):
        parsed,outcome=parse_message(gmail.message(row['id']),gmail.label);result['scanned']+=1
        if not parsed:result['skipped']+=1;continue
        result['recognized']+=1
        parsed_events.append(parsed)
        result['high_confidence_messages']+=parsed['eligible']
        result['review_only']+=1-parsed['eligible']
        oid=parsed['order_id']
        if oid not in seen:
            with db() as c:
                already=amazon.exists(c) and c.execute('SELECT 1 FROM amazon_orders WHERE order_id=?',(oid,)).fetchone()
            if not already:result['new_order_ids']+=1
            seen.add(oid)
    result['amount_messages']=sum(bool(o['amount']) for o in parsed_events)
    result['item_messages']=sum(bool(o['items']) for o in parsed_events)
    with db() as c:
        result['probable_orders']=sum(r['confidence']=='probable' for r in proposals(c,parsed_events))
    return result


def scan_page(db,gmail,query,cursor='',*,size=BATCH):
    response=gmail.page(query,cursor,size=size);count=0
    for row in response.get('messages',[]):
        mid=row['id']
        with db() as c:
            if c.execute('SELECT 1 FROM gmail_amazon_events e JOIN gmail_amazon_parser p ON p.message_key=e.message_key WHERE e.message_key=? AND p.version>=?',(message_key(mid),PARSER_VERSION)).fetchone():continue
        parsed,outcome=parse_message(gmail.message(mid),gmail.label)
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if get_meta(c,'enabled')!='1':raise GmailError('Automatic Gmail sync is paused.')
            count+=persist(c,mid,parsed,outcome)
    return count,response.get('nextPageToken','')


def sync(db, init, gmail):
    """Bounded recent pass and historical checkpoint; only local writes under SQLite lock."""
    init()
    with db() as c:
        ensure_schema(c)
        if get_meta(c,'enabled')!='1':raise GmailError('Enable Gmail sync after previewing messages.')
        if get_meta(c,'parser_version')!=str(PARSER_VERSION):
            for key in ('anchor','cursor','recent_anchor','recent_cursor','history_done'):set_meta(c,key,'')
            set_meta(c,'parser_version',PARSER_VERSION)
        anchor=get_meta(c,'anchor')
        if not anchor:
            anchor=str(int(datetime.now(timezone.utc).timestamp()));set_meta(c,'anchor',anchor)
            earliest=c.execute('SELECT MIN(posted) FROM transactions').fetchone()[0]
            cutoff=(date.fromisoformat(earliest)-timedelta(days=30)) if earliest else date.today()-timedelta(days=365)
            set_meta(c,'cutoff',int(datetime.combine(cutoff,datetime.min.time(),tzinfo=timezone.utc).timestamp()))
        cutoff=get_meta(c,'cutoff');cursor=get_meta(c,'cursor');done=get_meta(c,'history_done')=='1'
        # Resume the recent pass as well, using a fixed upper bound for stable page tokens.
        recent_anchor=get_meta(c,'recent_anchor') or str(int(datetime.now(timezone.utc).timestamp())+1)
        recent_cursor=get_meta(c,'recent_cursor');set_meta(c,'recent_anchor',recent_anchor)
    # One recent page and one historical page per run. Overlap is safely deduplicated.
    recent_start=int(recent_anchor)-30*86400
    n,recent_next=scan_page(db,gmail,f'after:{recent_start} before:{recent_anchor}',recent_cursor)
    with db() as c:
        set_meta(c,'recent_cursor',recent_next)
        if not recent_next:set_meta(c,'recent_anchor','')
    h=0
    if not done:
        h,next_cursor=scan_page(db,gmail,f'after:{cutoff} before:{anchor}',cursor)
        with db() as c:
            set_meta(c,'cursor',next_cursor)
            if not next_cursor:set_meta(c,'history_done','1')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if get_meta(c,'enabled')!='1':raise GmailError('Automatic Gmail sync is paused.')
        promote(c)
        matched=amazon.match(c)
        result={'processed':n+h,**matched,'history_complete':get_meta(c,'history_done')=='1'}
        set_meta(c,'last_success',datetime.now(timezone.utc).isoformat(timespec='seconds'))
        set_meta(c,'result',json.dumps(result));set_meta(c,'error','')
    return result


def status(db, live):
    result={'configured':bool(live and configured()),'enabled':False,'history_complete':False,'processed':0,'review_count':0,'review':[],'suggestions':[],'last_success':'','error':'','last_result':{},'interval_minutes':30}
    with db() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='gmail_amazon_events'").fetchone():return result
        ensure_schema(c)
        result.update(enabled=get_meta(c,'enabled')=='1',history_complete=get_meta(c,'history_done')=='1',last_success=get_meta(c,'last_success'),error=get_meta(c,'error'),last_result=json.loads(get_meta(c,'result','{}')))
        result['processed']=c.execute('SELECT COUNT(*) FROM gmail_amazon_events').fetchone()[0]
        query='''FROM gmail_amazon_events e WHERE e.order_id IS NOT NULL AND (e.event IN ('refund','cancelled') OR NOT EXISTS(SELECT 1 FROM amazon_order_links l WHERE l.order_id=e.order_id))'''
        result['review_count']=c.execute('SELECT COUNT(*) '+query).fetchone()[0]
        result['review']=[dict(r) for r in c.execute('SELECT e.order_id,e.event,e.day,e.amount,e.items,e.eligible '+query+' ORDER BY e.day DESC,e.order_id LIMIT 50')]
        result['suggestions']=review_suggestions(c)
        result['retry_after']=get_meta(c,'retry_after')
    return result


def run(db,init,live):
    if not live or not configured():return None
    if not LOCK.acquire(blocking=False):raise GmailError('An Amazon sync is already running.')
    try:
        result=sync(db,init,client())
        with db() as c:
            from operations_health import record
            record(c,'Gmail','ok');set_meta(c,'failures',0);set_meta(c,'retry_after','')
        return result
    except GmailError as exc:
        with db() as c:
            ensure_schema(c);set_meta(c,'error',str(exc))
            from operations_health import record
            record(c,'Gmail','error',str(exc))
            failures=min(5,int(get_meta(c,'failures','0'))+1);set_meta(c,'failures',failures)
            set_meta(c,'retry_after',(datetime.now(timezone.utc)+timedelta(minutes=min(360,30*2**(failures-1)))).isoformat(timespec='seconds'))
            # Expired pagination tokens can safely be reset; message hashes prevent duplicates.
            if 'HTTP 400' in str(exc):
                set_meta(c,'cursor','');set_meta(c,'recent_cursor','')
            if 'reconnect Gmail' in str(exc):set_meta(c,'enabled','0')
        raise
    finally:LOCK.release()


def background(db,init,live):
    if not live or not configured():return
    with db() as c:
        if get_meta(c,'enabled')!='1':return
        retry=get_meta(c,'retry_after')
        if retry and retry>datetime.now(timezone.utc).isoformat(timespec='seconds'):return
    try:run(db,init,live)
    except GmailError:pass  # Status contains a sanitized error; retry at next scheduled interval.


class Dismiss(BaseModel):
    order_id: str
    dismissed: bool=True


class Enable(BaseModel):
    enabled: bool
    confirm: bool=False
    preview_token: str=""


def install(app,db,init,live):
    @app.get('/api/amazon/gmail/status')
    def get_status():
        init();return status(db,live())
    @app.post('/api/amazon/gmail/dismiss')
    def dismiss(v:Dismiss):
        if not OID.fullmatch(v.order_id):raise HTTPException(422,'Invalid order ID')
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');ensure_schema(c)
            if not c.execute('SELECT 1 FROM gmail_amazon_events WHERE order_id=?',(v.order_id,)).fetchone():raise HTTPException(404,'Order evidence not found')
            if v.dismissed:
                c.execute('INSERT OR IGNORE INTO gmail_amazon_dismissed VALUES(?)',(v.order_id,))
                c.execute("UPDATE amazon_orders SET eligible=0 WHERE order_id=? AND source='gmail'",(v.order_id,))
            else:c.execute('DELETE FROM gmail_amazon_dismissed WHERE order_id=?',(v.order_id,))
        return {'ok':True}
    @app.post('/api/amazon/gmail/restore-dismissed')
    def restore_dismissed():
        init()
        with db() as c:
            ensure_schema(c);return {'restored':c.execute('DELETE FROM gmail_amazon_dismissed').rowcount}
    @app.post('/api/amazon/gmail/preview')
    def get_preview():
        global PREVIEW_TOKEN, PREVIEW_DEADLINE
        if not live() or not configured():raise HTTPException(409,'Install the Gmail credential on the primary first.')
        if not LOCK.acquire(blocking=False):raise HTTPException(409,'An Amazon sync is already running.')
        try:
            init();result=preview(db,client())
            PREVIEW_TOKEN=secrets.token_urlsafe(24);PREVIEW_DEADLINE=time.monotonic()+900
            return {**result,"preview_token":PREVIEW_TOKEN}
        except GmailError as exc:raise HTTPException(502,str(exc)) from None
        finally:LOCK.release()
    @app.post('/api/amazon/gmail/enable')
    def enable(v:Enable):
        global PREVIEW_TOKEN, PREVIEW_DEADLINE
        if not live() or not configured():raise HTTPException(409,'Install the Gmail credential on the primary first.')
        if v.enabled and (not v.confirm or not PREVIEW_TOKEN or time.monotonic()>PREVIEW_DEADLINE or not secrets.compare_digest(v.preview_token,PREVIEW_TOKEN)):
            raise HTTPException(422,'Preview recent messages and confirm automatic processing first.')
        init()
        with db() as c:
            ensure_schema(c);set_meta(c,'enabled','1' if v.enabled else '0')
        if v.enabled:PREVIEW_TOKEN=None;PREVIEW_DEADLINE=0
        return {'enabled':v.enabled}
    @app.post('/api/amazon/gmail/sync')
    def manual_sync():
        if not live() or not configured():raise HTTPException(409,'Install the Gmail credential on the primary first.')
        init()
        with db() as c:
            if get_meta(c,'enabled')!='1':raise HTTPException(409,'Enable Gmail synchronization after previewing messages.')
        try:return run(db,init,live())
        except GmailError as exc:raise HTTPException(502,str(exc)) from None
