"""Shared, bounded research collection. Facts only; never changes trading rules.

Network work runs only in a separate background worker. HTTP readers use stored
evidence. Collection time is not mislabeled as a publication or market tick time.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from hashlib import sha256
from io import BytesIO
import json
import os
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from catalog import BY_SYMBOL, CATALOG, supported_symbol
from research_financials import reporting_period, parse_financials
from research_sec import CIKS, parse_sec_financials

YAHOO = {
    '^GSPC': ('S&P 500', '지수'), '^KS11': ('코스피', '지수'),
    '^TNX': ('미국 10년 국채 수익률', '%'), 'KRW=X': ('달러/원 환율', '원/달러'),
    '^VIX': ('VIX 예상 변동성 지수', '지수'),
}
FRED = {
    'DGS10': ('미국 10년 국채 금리', '%'), 'DFF': ('미국 실효 연방기금 금리', '%'),
    'CPIAUCSL': ('미국 소비자물가지수', '지수'), 'UNRATE': ('미국 실업률', '%'),
}
# Bootstrap identifiers are public SEC/DART company identifiers, not API keys.
DART_CODES = {'005930':'00126380'}
HOSTS = frozenset(('dart.fss.or.kr','opendart.fss.or.kr','data.sec.gov','www.sec.gov','api.stlouisfed.org'))
DC = '{http://purl.org/dc/elements/1.1/}'


class SourceError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url, user_agent='FintechSandbox/1.0 (+https://github.com/jd6fcmyzdb-cmd/fintech-sandbox-beta)', limit=4_000_000):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password:
        raise SourceError('허용된 공식 데이터 주소만 조회할 수 있어요.')
    try:
        deadline=time.monotonic()+25
        with build_opener(NoRedirect()).open(Request(url,headers={'User-Agent':user_agent,'Accept':'application/json,application/xml,text/xml'}),timeout=12) as response:
            chunks=[];size=0
            while size<=limit:
                if time.monotonic()>deadline:raise SourceError('공급처 응답이 지연돼 다음 수집 때 다시 시도해요.')
                chunk=response.read1(min(65536,limit+1-size))
                if not chunk:break
                chunks.append(chunk);size+=len(chunk)
            body=b''.join(chunks)
    except HTTPError as error:
        raise SourceError('공급처 접근 제한 또는 오류 · HTTP '+str(error.code)) from None
    except (OSError,TimeoutError):
        raise SourceError('공급처 연결에 실패해 다시 수집할 예정이에요.') from None
    if len(body)>limit:raise SourceError('공급처 응답 크기가 허용 범위를 넘었어요.')
    return body


def number(value):
    try:result=Decimal(str(value))
    except (InvalidOperation,ValueError,TypeError):raise SourceError('수치를 확인하지 못했어요.') from None
    if not result.is_finite():raise SourceError('유효한 수치가 아니에요.')
    return str(result)


def xml_root(body):
    if b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():raise SourceError('지원하지 않는 XML 형식이에요.')
    try:return ET.fromstring(body)
    except ET.ParseError:raise SourceError('공시 응답 형식을 확인하지 못했어요.') from None


def safe_link(value, host):
    p=urlsplit(value or '')
    if p.scheme=='http' and p.hostname==host:value='https://'+value[7:];p=urlsplit(value)
    if p.scheme!='https' or p.hostname!=host or p.username or p.password:return ''
    return value[:1500]


def parse_dart_rss(body):
    rows=[]
    for item in xml_root(body).findall('./channel/item')[:100]:
        creator=(item.findtext(DC+'creator') or '').strip()
        stock=next((s for s in CATALOG if s['region']=='KR' and creator in [s['name'],*s['aliases']]),None)
        link=safe_link(item.findtext('link'),'dart.fss.or.kr')
        match=re.search(r'(?:rcpNo|rcpNo=)(?:=)?(\d{14})',link)
        if not stock or not link or not match:continue
        try:published=parsedate_to_datetime(item.findtext('pubDate')).timestamp()
        except (ValueError,TypeError,AttributeError):published=None
        rows.append(dict(id=match[1],symbol=stock['symbol'],title=(item.findtext('title') or '공시')[:500],url=link,published_at=published))
    return rows


class Research:
    def __init__(self, accounts, market, enabled=True):
        self.accounts,self.database,self.market=accounts,accounts.database,market
        self.enabled=enabled and os.getenv('RESEARCH_ENABLED','1')!='0'
        self.dart_key=os.getenv('DART_API_KEY','').strip()
        self.fred_key=os.getenv('FRED_API_KEY','').strip()
        self.sec_agent=os.getenv('SEC_USER_AGENT','').strip()
        self.next_attempt=0;self.next_companies=0;self.slot=threading.Lock()
        with closing(self.database.connect()) as db,db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS research_jobs (
                    job TEXT PRIMARY KEY,next_run REAL NOT NULL,lease_until REAL NOT NULL DEFAULT 0,
                    last_attempt REAL NOT NULL DEFAULT 0,last_success REAL NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',failures INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS research_observations (
                    source TEXT NOT NULL,series TEXT NOT NULL,observed_on TEXT NOT NULL,
                    value TEXT NOT NULL,unit TEXT NOT NULL,first_seen REAL NOT NULL,last_seen REAL NOT NULL,
                    PRIMARY KEY(source,series,observed_on,first_seen)
                );
                CREATE TABLE IF NOT EXISTS research_documents (
                    source TEXT NOT NULL,document_id TEXT NOT NULL,symbol TEXT NOT NULL,
                    title TEXT NOT NULL,url TEXT NOT NULL,published_at REAL,published_on TEXT,
                    first_seen REAL NOT NULL,last_seen REAL NOT NULL,
                    PRIMARY KEY(source,document_id,symbol)
                );
                CREATE TABLE IF NOT EXISTS research_financials (
                    symbol TEXT PRIMARY KEY,body TEXT NOT NULL,collected_at REAL NOT NULL
                );
            ''')
        self.ensure_jobs()

    def ensure_jobs(self):
        jobs=['dart:rss']+['yahoo:'+s for s in YAHOO]
        if self.dart_key:jobs+=['dart:codes']
        if self.fred_key:jobs+=['fred:'+s for s in FRED]
        if self.sec_agent:jobs+=['sec:codes']
        with closing(self.database.connect()) as db,db:
            for job in jobs:db.execute('INSERT INTO research_jobs(job,next_run) VALUES(?,0) ON CONFLICT(job) DO NOTHING',(job,))
            if self.dart_key:
                # An old pod can see jobs introduced by a new pod during rollout.
                # Recover only that fixed compatibility error, not API failures.
                db.execute("UPDATE research_jobs SET next_run=0,lease_until=0,error='' WHERE job LIKE ? AND error=?",('financial:%','지원하지 않는 수집 작업이에요.'))

    def owned_symbols(self):
        # Only collect company detail for symbols actually followed by someone.
        symbols=set()
        for uid in self.accounts.user_ids():
            # No per-user DB initialization or external calls from this collector.
            from database import Database
            database=Database(self.accounts.directory/f'portfolio-{uid}.sqlite3',f'fintech_user_{uid}',self.database.url)
            with closing(database.connect()) as db:
                try:symbols.update(r['symbol'] for r in db.execute('SELECT * FROM holdings') if not dict(r).get('archived'))
                except Exception:
                    # A concurrently created account may not have its tables yet.
                    continue
        return sorted(symbols & BY_SYMBOL.keys())

    def company_jobs(self):
        dart=self.accounts.setting('research-dart-codes') or DART_CODES
        sec={**CIKS,**(self.accounts.setting('research-sec-codes') or {})}
        jobs=[]
        for s in self.owned_symbols():
            if BY_SYMBOL[s]['region']=='KR':
                if self.dart_key and s in dart:jobs.extend(['dart:'+s,'financial:'+s])
                elif s in DART_CODES:jobs.append('rss:'+s)
            elif self.sec_agent and s in sec:jobs.extend(['sec:'+s,'secfinancial:'+s])
        with closing(self.database.connect()) as db,db:
            for job in jobs:db.execute('INSERT INTO research_jobs(job,next_run) VALUES(?,0) ON CONFLICT(job) DO NOTHING',(job,))

    def store_observations(self, source, series, rows, unit, now):
        validated=[]
        # Korean trading dates advance before UTC does; do not drop today's KOSPI bar.
        zone=ZoneInfo('Asia/Seoul') if source=='yahoo' and series=='^KS11' else timezone.utc
        today=datetime.fromtimestamp(now,zone).date()
        for row in rows[-550:]:
            day=datetime.strptime(row['date'],'%Y-%m-%d').date()
            if day>today:continue
            validated.append((source,series,day.isoformat(),number(row['value']),unit,now,now))
        if not validated:raise SourceError('저장할 관측값이 아직 없어요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            old={}
            for row in db.execute('SELECT observed_on,value,first_seen FROM research_observations WHERE source=? AND series=? ORDER BY first_seen DESC',(source,series)):
                old.setdefault(row['observed_on'],dict(row))
            inserts=[];updates=[]
            for row in validated:
                prior=old.get(row[2])
                if prior and prior['value']==row[3]:updates.append((now,source,series,row[2],prior['first_seen']))
                else:inserts.append(row)
            db.executemany('INSERT INTO research_observations(source,series,observed_on,value,unit,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)',inserts)
            db.executemany('UPDATE research_observations SET last_seen=? WHERE source=? AND series=? AND observed_on=? AND first_seen=?',updates)
            db.execute('DELETE FROM research_observations WHERE observed_on<?',((today-timedelta(days=1100)).isoformat(),))

    def store_documents(self, source, rows, now):
        values=[]
        for r in rows[:100]:
            if r['symbol'] not in BY_SYMBOL:continue
            if r.get('published_at') and r['published_at']>now+300:continue
            day=r.get('published_on')
            if not day and r.get('published_at'):day=datetime.fromtimestamp(r['published_at'],timezone.utc).date().isoformat()
            values.append((source,str(r['id'])[:120],r['symbol'],str(r['title'])[:500],r['url'],r.get('published_at'),day,now,now))
        with closing(self.database.connect()) as db,db:
            db.executemany('INSERT INTO research_documents(source,document_id,symbol,title,url,published_at,published_on,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?) '
                           'ON CONFLICT(source,document_id,symbol) DO UPDATE SET title=excluded.title,url=excluded.url,last_seen=excluded.last_seen,published_at=COALESCE(excluded.published_at,research_documents.published_at),published_on=COALESCE(excluded.published_on,research_documents.published_on)',values)
            db.execute('DELETE FROM research_documents WHERE first_seen<?',(now-400*86400,))

    def collect(self, job, now):
        source,series=job.split(':',1)
        if source=='secfinancial':
            cik={**CIKS,**(self.accounts.setting('research-sec-codes') or {})}.get(series)
            if not self.sec_agent or not cik or not re.fullmatch(r'\d{10}',cik):raise SourceError('SEC 운영자 연락처·기업 식별 정보가 필요해요.')
            data=json.loads(download('https://data.sec.gov/api/xbrl/companyfacts/CIK'+cik+'.json',self.sec_agent,limit=12_000_000))
            parsed=parse_sec_financials(data,cik,now)
            if not parsed:raise SourceError('최근 SEC 공시에서 같은 기간·통화·계정으로 비교 가능한 실적을 찾지 못했어요.')
            with closing(self.database.connect()) as db,db:
                db.execute('INSERT INTO research_financials(symbol,body,collected_at) VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET body=excluded.body,collected_at=excluded.collected_at',(series,json.dumps(parsed,ensure_ascii=False),now))
            callback=getattr(self,'on_financial_update',None)
            if callback:callback(series,now)
            return 86400
        if source=='financial':
            code=(self.accounts.setting('research-dart-codes') or DART_CODES).get(series)
            if not code or not self.dart_key:raise SourceError('DART 기업코드·키가 필요해요.')
            period=reporting_period(datetime.fromtimestamp(now,ZoneInfo('Asia/Seoul')).date())
            parsed=None
            for basis in ('CFS','OFS'):
                query=urlencode(dict(crtfc_key=self.dart_key,corp_code=code,bsns_year=period['year'],reprt_code=period['code'],fs_div=basis))
                result=json.loads(download('https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json?'+query))
                if result.get('status') not in ('000','013'):raise SourceError('DART 재무정보 인증·공급처 상태를 확인해 주세요.')
                if result.get('status')=='000':
                    parsed=parse_financials(result.get('list',[]),period,basis,now)
                    if parsed:break
            if not parsed:raise SourceError('같은 기간으로 비교 가능한 공시 실적을 아직 찾지 못했어요.')
            with closing(self.database.connect()) as db,db:
                db.execute('INSERT INTO research_financials(symbol,body,collected_at) VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET body=excluded.body,collected_at=excluded.collected_at',(series,json.dumps(parsed,ensure_ascii=False),now))
            callback=getattr(self,'on_financial_update',None)
            if callback:callback(series,now)
            return 86400
        if source=='yahoo':
            import yfinance
            provider=getattr(self.market,'provider',None)
            # Share the same upstream request budget as the stock collector.
            if provider and hasattr(provider,'budget') and not provider.budget.allow('all',12,60):raise SourceError('공유 시세 조회 한도 · 다음 수집 때 다시 시도해요.')
            frame=yfinance.Ticker(series).history(period='3mo',interval='1d',auto_adjust=False,actions=False,timeout=10)
            rows=[dict(date=stamp.date().isoformat(),value=str(row['Close'])) for stamp,row in frame.sort_index().iterrows()]
            self.store_observations('yahoo',series,rows,YAHOO[series][1],now);return 1800
        if source=='fred':
            if not self.fred_key:raise SourceError('FRED API 키가 필요해요.')
            query=urlencode(dict(series_id=series,api_key=self.fred_key,file_type='json',sort_order='desc',limit=400))
            result=json.loads(download('https://api.stlouisfed.org/fred/series/observations?'+query))
            rows=[dict(date=r['date'],value=r['value']) for r in reversed(result.get('observations',[])) if r.get('value') not in (None,'.')]
            self.store_observations('fred',series,rows,FRED[series][1],now);return 21600
        if source=='dart' and series=='codes':
            body=download('https://opendart.fss.or.kr/api/corpCode.xml?'+urlencode(dict(crtfc_key=self.dart_key)),limit=8_000_000)
            mapping={}
            try:
                with ZipFile(BytesIO(body)) as archive:
                    info=archive.getinfo('CORPCODE.xml')
                    if info.file_size>60_000_000:raise SourceError('기업 목록이 너무 커요.')
                    with archive.open(info) as stream:
                        deadline=time.monotonic()+20
                        for _,element in ET.iterparse(stream,events=('end',)):
                            if element.tag=='list':
                                if time.monotonic()>deadline:raise SourceError('기업 목록 처리가 지연돼 다음 수집 때 다시 시도해요.')
                                stock=(element.findtext('stock_code') or '').strip();code=element.findtext('corp_code') or ''
                                if stock in BY_SYMBOL and re.fullmatch(r'\d{8}',code):mapping[stock]=code
                                element.clear()
            except (KeyError,ValueError,ET.ParseError):raise SourceError('DART 기업 목록 응답을 확인하지 못했어요.') from None
            if not mapping:raise SourceError('DART 기업 식별 목록이 비어 있어요.')
            self.accounts.save_setting('research-dart-codes',mapping);return 7*86400
        if source=='dart' and series=='rss':
            self.store_documents('dart',parse_dart_rss(download('https://dart.fss.or.kr/api/todayRSS.xml')),now);return 300
        if source=='rss':
            self.store_documents('dart',parse_dart_rss(download('https://dart.fss.or.kr/api/companyRSS.xml?crpCd='+DART_CODES[series])),now);return 1800
        if source=='dart':
            code=(self.accounts.setting('research-dart-codes') or DART_CODES).get(series)
            if not code or not self.dart_key:raise SourceError('DART 기업 식별 목록 또는 키를 준비 중이에요.')
            day=datetime.fromtimestamp(now,timezone.utc).date()
            query=urlencode(dict(crtfc_key=self.dart_key,corp_code=code,bgn_de=(day-timedelta(days=30)).strftime('%Y%m%d'),end_de=day.strftime('%Y%m%d'),page_count=100))
            result=json.loads(download('https://opendart.fss.or.kr/api/list.json?'+query))
            if result.get('status') not in ('000','013'):raise SourceError('DART 인증키 또는 공급처 응답 상태를 확인해 주세요.')
            rows=[]
            for r in result.get('list',[]):
                if not re.fullmatch(r'\d{14}',r.get('rcept_no','')):continue
                # API gives a receipt date only; do not invent an exact publication time.
                received=r.get('rcept_dt','')
                day=datetime.strptime(received,'%Y%m%d').date().isoformat() if re.fullmatch(r'\d{8}',received) else None
                rows.append(dict(id=r['rcept_no'],symbol=series,title=r.get('report_nm','공시'),url='https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+r['rcept_no'],published_at=None,published_on=day))
            self.store_documents('dart',rows,now);return 1800
        if source=='sec' and series=='codes':
            result=json.loads(download('https://www.sec.gov/files/company_tickers.json',self.sec_agent))
            mapping={r['ticker'].replace('-','.'):str(r['cik_str']).zfill(10) for r in result.values() if r.get('ticker','').replace('-','.') in BY_SYMBOL}
            if not mapping:raise SourceError('SEC 기업 목록을 확인하지 못했어요.')
            self.accounts.save_setting('research-sec-codes',mapping);return 7*86400
        if source=='sec':
            cik={**CIKS,**(self.accounts.setting('research-sec-codes') or {})}.get(series)
            if not cik or not self.sec_agent:raise SourceError('SEC 식별 정보·연락처 설정이 필요해요.')
            result=json.loads(download('https://data.sec.gov/submissions/CIK'+cik+'.json',self.sec_agent))
            recent=result.get('filings',{}).get('recent',{});rows=[]
            for i,acc in enumerate(recent.get('accessionNumber',[])[:60]):
                if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',acc):continue
                document=recent.get('primaryDocument',[])[i]
                if not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',document):continue
                day=recent.get('filingDate',[])[i];form=recent.get('form',[])[i]
                rows.append(dict(id=acc,symbol=series,title=form+' · '+day,
                                 url='https://www.sec.gov/Archives/edgar/data/'+str(int(cik))+'/'+acc.replace('-','')+'/'+document,published_at=None,published_on=day))
            self.store_documents('sec',rows,now);return 3600
        raise SourceError('지원하지 않는 수집 작업이에요.')

    def step(self, now=None):
        now=time.time() if now is None else now
        if not self.enabled or now<self.next_attempt or not self.slot.acquire(False):return
        self.next_attempt=now+15
        try:
            if now>=self.next_companies:
                self.company_jobs();self.next_companies=now+300
            with closing(self.database.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                # Small observations must not queue behind a large identifier archive.
                row=db.execute("SELECT job FROM research_jobs WHERE next_run<=? AND lease_until<=? AND (job LIKE ? OR job LIKE ? OR job LIKE ? OR job LIKE ? OR job LIKE ? OR job LIKE ? OR job LIKE ?) ORDER BY next_run,CASE WHEN job IN ('dart:codes','sec:codes') THEN 1 ELSE 0 END,job LIMIT 1",(now,now,'dart:%','rss:%','fred:%','yahoo:%','sec:%','financial:%','secfinancial:%')).fetchone()
                if not row:return
                job=row['job'];db.execute('UPDATE research_jobs SET lease_until=?,last_attempt=? WHERE job=?',(now+90,now,job))
            try:interval=self.collect(job,now)
            except Exception as error:
                # Never persist provider exception strings (may include API keys).
                message=str(error) if isinstance(error,SourceError) else '자료 형식·연결 오류로 수집을 재시도할 예정이에요.'
                with closing(self.database.connect()) as db,db:
                    db.execute('UPDATE research_jobs SET error=?,failures=failures+1,next_run=?,lease_until=0 WHERE job=?',(message,now+900,job))
            else:
                with closing(self.database.connect()) as db,db:
                    db.execute('UPDATE research_jobs SET error=?,failures=0,last_success=?,next_run=?,lease_until=0 WHERE job=?',('',now,now+interval,job))
        finally:self.slot.release()

    def snapshot(self,symbol):
        symbol=supported_symbol(symbol);now=time.time()
        with closing(self.database.connect()) as db:
            jobs=[dict(r) for r in db.execute('SELECT * FROM research_jobs')]
            observations=[dict(r) for r in db.execute('SELECT * FROM research_observations ORDER BY observed_on DESC,first_seen DESC LIMIT 7000')]
            documents=[dict(r) for r in db.execute('SELECT * FROM research_documents WHERE symbol=? ORDER BY first_seen DESC LIMIT 30',(symbol,))]
        macros=[]
        for source,mapping in [('yahoo',YAHOO),('fred',FRED)]:
            if source=='fred' and not self.fred_key:continue
            for series,(label,unit) in mapping.items():
                selected=[r for r in observations if r['source']==source and r['series']==series]
                by_day={}
                for r in selected:by_day.setdefault(r['observed_on'],r)
                rows=list(by_day.values());latest=rows[0] if rows else None;previous=rows[1] if len(rows)>1 else None
                job=next((j for j in jobs if j['job']==source+':'+series),{})
                delta=str(Decimal(latest['value'])-Decimal(previous['value'])) if previous and latest else None
                macros.append(dict(series=series,name=label,source='FRED' if source=='fred' else 'Yahoo Finance',unit=unit,
                                   url='https://fred.stlouisfed.org/series/'+series if source=='fred' else 'https://finance.yahoo.com/quote/'+series+'/',
                                   latest=latest,change=delta,previous_date=previous['observed_on'] if previous else None,
                                   status='error' if job.get('error') else 'ready' if latest else 'pending',error=job.get('error',''),
                                   stale=bool(latest and now-latest['last_seen']>86400)))
        evidence=[]
        try:
            q=(self.market.view([symbol])['quotes'][0] if hasattr(self.market,'view') else self.market.quote(symbol));evidence.append(dict(kind='price',label='저장된 종목 가격',value=q['price'],source=self.market.name,
                observed_at=q.get('timestamp'),collected_at=q.get('received_at'),eligible=bool(q.get('eligible')),
                url='https://finance.yahoo.com/quote/'+BY_SYMBOL[symbol]['ticker']+'/' if getattr(self.market,'source','')=='yahoo' else 'https://apiportal.koreainvestment.com/'))
        except (ValueError,AttributeError):pass
        try:
            snapshot=self.market.indicator_snapshot(symbol)
            snapshot=snapshot.get('snapshot',snapshot) if snapshot else None
            if snapshot:evidence.append(dict(kind='daily',label='지표 계산 기준 일봉',source=self.market.name,date=snapshot.get('day'),
                                            note='현재 룰은 이 일봉의 수치로 판단해요. 공시·거시정보는 아직 매매 조건에 자동 반영하지 않아요.'))
        except (ValueError,AttributeError):pass
        related=[j for j in jobs if j['job'] in ('dart:rss','dart:'+symbol,'financial:'+symbol,'secfinancial:'+symbol,'rss:'+symbol,'sec:'+symbol,'dart:codes','sec:codes')]
        payload=dict(symbol=symbol,name=BY_SYMBOL[symbol]['name'],generated_at=now,enabled=self.enabled,
                     configured=dict(dart=bool(self.dart_key),fred=bool(self.fred_key),sec=bool(self.sec_agent)),
                     market_evidence=evidence,macro=macros,documents=documents,jobs=related,
                     analysis=dict(mode='observed_facts',decision='투자 판단 보류 · 관측 근거 모음',
                       note='AI의 매수·매도 추천이 아니에요. 공시 제목만으로 호재·악재를 단정하지 않아요. 서로 다른 날짜의 자료를 같은 시점처럼 해석하지 마세요.'),
                     limitations=['키 없는 DART RSS는 최근 50건·일부 기업의 최근 공시만 수집하므로 누락될 수 있어요.',
                                  'Yahoo 자료는 일별 관측값으로 당일 값이 바뀔 수 있어요. 공식 경제통계와 구분해요.',
                                  'FRED는 키 연결 후 수집해요. 미국 공시는 SEC_USER_AGENT 설정과 공급처 접근 허용이 필요해요.',
                                  '최초 수집 시각 이전에 이 정보를 알았다고 가정할 수 없어요. 새 자료를 과거 검증에 소급 적용하지 않아요.'])
        payload['evidence_id']=sha256(json.dumps(dict(evidence=evidence,macro=[(m['series'],m['latest']) for m in macros],documents=documents),sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
        return payload
