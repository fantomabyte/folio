"""Read only cached summaries from a local ODS workbook; never evaluate formulas."""
import base64, binascii, hashlib, io, re, zipfile
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree import ElementTree as ET
from pydantic import BaseModel, Field
import planning as p
import json

T='{urn:oasis:names:tc:opendocument:xmlns:table:1.0}'
O='{urn:oasis:names:tc:opendocument:xmlns:office:1.0}'
X='{urn:oasis:names:tc:opendocument:xmlns:text:1.0}'
MONTHS={m:i+1 for i,m in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split())}
MAX_FILE=4*1024*1024;MAX_XML=12*1024*1024


def decode(value):
    try:raw=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error):p.fail('Invalid workbook encoding')
    if len(raw)>MAX_FILE:p.fail('Workbook exceeds 4 MiB')
    return raw


def text(c):return ' '.join(''.join(x.itertext()) for x in c.findall(X+'p')).strip()[:200]
def money(c):
    if c is None:return None
    if c.get(O+'value-type') not in ('float','currency'):return None
    try:
        d=Decimal(c.get(O+'value','NaN'))
        if not d.is_finite() or abs(d)>Decimal(p.MAX)/100:return None
        return int((d*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    except (InvalidOperation,ValueError):return None


def parse(raw,year):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>200 or z.namelist().count('content.xml')!=1 or z.getinfo('content.xml').file_size>MAX_XML:p.fail('Unsupported workbook size or structure')
            if z.getinfo('mimetype').file_size>128 or z.read('mimetype')!=b'application/vnd.oasis.opendocument.spreadsheet':p.fail('Expected an ODS spreadsheet')
            xml=z.read('content.xml')
        xml=xml.decode('utf-8')
        if '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper() or '\x00' in xml:p.fail('XML declarations not allowed')
        root=ET.fromstring(xml)
    except (zipfile.BadZipFile,KeyError,ET.ParseError,RuntimeError,NotImplementedError,UnicodeError):p.fail('Invalid ODS workbook')
    results=[]; skipped=[];seen=set()
    sheets=root.findall('.//'+O+'spreadsheet/'+T+'table')
    if len(sheets)>100:p.fail('Too many worksheets')
    for sheet in sheets:
        name=sheet.get(T+'name','')[:200];m=re.fullmatch(r'([A-Za-z]{3})\s+(\d{1,2})\s*[-\u2013]\s*([A-Za-z]{3})\s+(\d{1,2})',name)
        if not m:skipped.append(name);continue
        try:
            start=date(year,MONTHS[m[1]],int(m[2]));stop=date(year+(MONTHS[m[3]]<start.month),MONTHS[m[3]],int(m[4]))
        except (ValueError,KeyError):skipped.append(name);continue
        if stop-start!=timedelta(days=13) or start.isoformat() in seen:skipped.append(name);continue
        cells={};ri=0
        try:
            for r in sheet.findall(T+'table-row'):
                rep=int(r.get(T+'number-rows-repeated','1'))
                if rep<1:raise ValueError()
                ci=0
                for c in r:
                    if c.tag not in (T+'table-cell',T+'covered-table-cell'):continue
                    cp=int(c.get(T+'number-columns-repeated','1'))
                    if cp<1:raise ValueError()
                    for i in range(ri,min(ri+rep,25)):
                        for j in range(ci,min(ci+cp,14)):cells[(i+1,j+1)]=c
                    ci+=cp
                    if ci>=14:break
                ri+=rep
                if ri>=25:break
        except ValueError:skipped.append(name);continue
        def label(r,c):return text(cells[(r,c)]) if (r,c) in cells else ''
        def val(r,c):return money(cells.get((r,c)))
        if label(3,1)!='To Bills' or label(3,5)!='To Other' or label(21,10)!='Total' or label(1,10)!='Debit Budget':skipped.append(name);continue
        budget=[{'category':label(r,10),'amount':val(r,11),'actual':val(r,12)} for r in range(3,21) if label(r,10) and val(r,11) is not None and val(r,11)>=0]
        plan=[]
        for r in range(5,19):
            n,cat,amount=label(r,1),label(r,2),val(r,3)
            if n and cat and cat.casefold()!='mixed' and cat.strip().lower() not in p.TRANSFERS and amount is not None and amount>0:
                plan.append({'key':'bill-'+str(r),'name':n,'category':cat,'kind':'bill','amount':amount})
            n,amount=label(r,5),val(r,7)
            if r>=7 and n and amount is not None and amount>0:
                plan.append({'key':'fund-'+str(r),'name':n,'category':next((b['category'] for b in budget if 'saving' in b['category'].casefold() and 'transfer' in b['category'].casefold()),'Savings Transfers'),'kind':'contribution','amount':amount})
        record={'start':start.isoformat(),'end':stop.isoformat(),'sheet':name,'to_bills':val(4,3),'to_other':val(4,7),'allocated':val(4,9),'budget':val(21,11),'budget_actual':val(21,12),'recorded_remaining':val(22,12),'budget_lines':budget,'plan_lines':plan,'future':stop>=date.today()}
        results.append(record);seen.add(record['start'])
    return {'records':results,'skipped':skipped,'digest':hashlib.sha256(raw).hexdigest(),'warning':'Cached worksheet values only. Formulas are not recalculated. Future or unfinished sheets may contain copied values. No transactions or payments are imported.'}


class Preview(BaseModel):
    data:str=Field(max_length=6*1024*1024);year:int=Field(ge=1900,le=2200)
class Import(Preview):
    digest:str=Field(min_length=64,max_length=64);starts:list[date]=Field(min_length=1,max_length=100)
class Seed(BaseModel):start:date
class TemplateLine(BaseModel):key:str=Field(max_length=40);account:int
class SeedPlan(Seed):lines:list[TemplateLine]=Field(min_length=1,max_length=50)


def install(app,db,init):
    @app.post('/api/planning/ods/preview')
    def preview(v:Preview):return parse(decode(v.data),v.year)
    @app.post('/api/planning/ods/import')
    def apply(v:Import):
        d=parse(decode(v.data),v.year)
        if d['digest']!=v.digest:p.fail('Workbook changed; preview again',409)
        selected={s.isoformat() for s in v.starts};found=[r for r in d['records'] if r['start'] in selected]
        if len(found)!=len(selected):p.fail('Select only recognized worksheets')
        if any(r['future'] for r in found):p.fail('Only completed-date worksheets can be archived')
        init();added=0
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for r in found:
                added+=c.execute('INSERT OR IGNORE INTO pp_archive VALUES(?,?)',(r['start'],json.dumps(r,ensure_ascii=False))).rowcount
            p.audit(c,None,'Archive ODS summaries',{'starts':sorted(selected),'added':added})
        return {'added':added,'skipped':len(found)-added}
    @app.post('/api/planning/period/{start}/seed-budget')
    def seed(start:str,v:Seed):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p.period(c,start,True);r=c.execute('SELECT record FROM pp_archive WHERE start=?',(v.start.isoformat(),)).fetchone()
            if not r:p.fail('Archive not found',404)
            added=0
            for b in json.loads(r[0])['budget_lines']:
                added+=c.execute('INSERT OR IGNORE INTO pp_budget VALUES(?,?,?)',(start,b['category'],b['amount'])).rowcount
            p.audit(c,start,'Copy archived category limits',{'source':v.start.isoformat(),'added':added})
        return {'added':added}

    @app.post('/api/planning/period/{start}/seed-plan')
    def seed_plan(start:str,v:SeedPlan):
        init()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');p.period(c,start,True);r=c.execute('SELECT record FROM pp_archive WHERE start=?',(v.start.isoformat(),)).fetchone()
            if not r:p.fail('Archive not found',404)
            templates={x['key']:x for x in json.loads(r[0]).get('plan_lines',[])};keys=set();added=0
            for line in v.lines:
                if line.key in keys or line.key not in templates:p.fail('Invalid worksheet line')
                keys.add(line.key);p.account(c,line.account,'cash');x=templates[line.key]
                if c.execute('SELECT 1 FROM pp_item WHERE period=? AND name=? AND kind=?',(start,x['name'],x['kind'])).fetchone():continue
                c.execute('INSERT INTO pp_item(period,name,kind,category,account,amount,confirmed) VALUES(?,?,?,?,?,?,0)',(start,x['name'],x['kind'],x['category'],line.account,x['amount']));added+=1
            p.audit(c,start,'Copy selected ODS plan items',{'source':v.start.isoformat(),'added':added})
        return {'added':added}
