from contextlib import closing
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie, CookieError
from hashlib import sha256
from base64 import b64encode
from pathlib import Path
import json
import math
import os
import re
import smtplib
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
from urllib.parse import urlsplit
from accounts import Accounts, SESSION_SECONDS
from database import Database, DATABASE_ERRORS, failure_hint
from history import sample_history
from kis import KisClient
from security import RateLimiter
from push import Push
from yahoo import YahooClient
from catalog import CATALOG, BY_SYMBOL, STOCKS, supported_symbol
from shared_market import SharedMarket, INTERVAL
from paper import Paper, PUSH_BASE
from indicators import validate_config, describe, matches, calculate_series, readings
from reporting import alert_message, korea_time, WEEKLY_ID_BASE
from capture_ai import CaptureAI, CaptureLimit, CONSENT_VERSION, IMAGE_CONSENT_VERSION
from workers import Worker
from chart_context import chart_context
from rule_replay import replay as rule_replay, preview as rule_preview
from rule_diagnostics import verify_rule_flow
import presentation
import signals
from feedback import Feedback
from sheets_sync import SheetsSync
from research import Research
from research_signals import ResearchSignals

ROOT = Path(__file__).resolve().parent
READ_ONLY_POSTS=frozenset(('/api/chart','/api/paper/state','/api/paper/replay','/api/paper/draft-replay','/api/validations','/api/validations/detail','/api/indicator-state'))

class PortfolioBusy(Exception):
    pass
OCR_BASE = '/assets/ocr/6.0.1/'
OCR_ASSETS = {OCR_BASE + name: 'text/javascript; charset=utf-8' for name in
              ('tesseract.min.js', 'worker.min.js', 'tesseract-core-lstm.wasm.js', 'tesseract-core-simd-lstm.wasm.js')}
OCR_ASSETS.update({OCR_BASE + name: 'application/wasm' for name in
                   ('tesseract-core-lstm.wasm', 'tesseract-core-simd-lstm.wasm')})
OCR_ASSETS.update({OCR_BASE + 'lang/' + language + '.traineddata.gz': 'application/gzip'
                  for language in ('kor', 'eng')})
ALIASES = {alias: row['symbol'] for row in CATALOG for alias in [row['name'], *row['aliases']]}
TYPES = {'above': '목표가 이상', 'below': '목표가 이하', 'stop': '산 가격보다 내려감', 'profit': '산 가격보다 올라감', 'indicators': '주가 상태'}


def candidates(text):
    rows = {}
    for line in text.splitlines():
        line = unicodedata.normalize('NFKC', line)
        compact = re.sub(r'\s+', '', line).upper()
        matches = {symbol for name, symbol in ALIASES.items() if name.upper() in compact}
        matches.update(re.findall(r'(?<![\d,.])\d{6}(?![\d,.])', line))
        matches.update(re.findall(r'\(([A-Z]{1,5}(?:[.-][A-Z]{1,2})?)\)', line))
        matches.update(token for token in re.findall(r'\b[A-Z]{1,5}\b', line)
                       if token in {'TSLA', 'AAPL', 'NVDA', 'MSFT', 'AMZN', 'GOOG', 'GOOGL', 'META', 'AMD', 'QQQ', 'SPY'})
        for symbol in sorted(matches & STOCKS.keys()):
            row = rows.setdefault(symbol, dict(symbol=symbol, name=STOCKS.get(symbol, symbol), average='', quantity=''))
            for field, pattern in [('average', r'(?:평균\s*매수\s*(?:가|단가)|평단가|매입단가)'),
                                   ('quantity', r'(?:보유\s*수량|수량)')]:
                match = re.search(pattern + r'\s*[:：]?\s*[₩$]?\s*(\d[\d,]*(?:\.\d+)?)', line)
                if match and len(matches) == 1:
                    row[field] = match.group(1).replace(',', '')
    return list(rows.values())[:50]


def number(value, label, optional=False):
    if optional and value in ('', None):
        return None
    try:
        result = Decimal(str(value))
        if not result.is_finite() or not Decimal(0) < result <= Decimal('1000000000000'):
            raise ValueError
        return str(result)
    except (InvalidOperation, ValueError):
        raise ValueError(f'{label}에 올바른 양수를 입력하세요.') from None


def rule_values(data, holding):
    kind = data['kind']
    if kind not in TYPES or kind == 'indicators':
        raise ValueError('조건을 선택하세요.')
    value = Decimal(number(data['value'], '조건 값'))
    if kind not in ('stop', 'profit'):
        return value, value
    if not holding['average'] or (kind == 'stop' and value >= 100):
        raise ValueError('평균 매수가와 유효한 변동률이 필요합니다. 손절률은 100% 미만입니다.')
    if holding['average_currency'] != BY_SYMBOL[holding['symbol']]['currency']:
        raise ValueError('평균 매수가와 시세의 통화가 달라 손익률을 비교할 수 없습니다. 같은 통화의 평균 매수가를 입력하거나 가격·주가 상태 알림을 이용해 주세요.')
    sign = -1 if kind == 'stop' else 1
    return value, Decimal(holding['average']) * (1 + sign * value / 100)


def condition_reached(kind, price, threshold):
    return price >= threshold if kind in ('above', 'profit') else price <= threshold


class App:
    def __init__(self, path, allow_mail=True, kis=None, market=None, database=None):
        self.path = path
        self.database = database or Database(path, 'fintech_user_1')
        self.market = market if market is not None else kis
        self.demo = self.market is None
        self.source = getattr(self.market, 'source', 'kis') if not self.demo else 'test'
        self.lock = threading.Lock()
        self.last_check = None
        self.smtp = {name: os.getenv('SMTP_' + name.upper(), '') for name in
                     ('host', 'port', 'user', 'password', 'from', 'to')}
        self.mail_enabled = allow_mail and not self.demo and all(self.smtp[k] for k in ('host', 'user', 'password', 'from', 'to'))
        with closing(self.db()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS holdings (
                    symbol TEXT PRIMARY KEY, name TEXT NOT NULL, average TEXT, quantity TEXT
                );
                CREATE TABLE IF NOT EXISTS rules (
                    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL REFERENCES holdings ON DELETE CASCADE,
                    kind TEXT NOT NULL, value TEXT NOT NULL, threshold TEXT NOT NULL,
                    created REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                    mode TEXT NOT NULL, last_quote REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS quotes (
                    symbol TEXT NOT NULL, mode TEXT NOT NULL, price TEXT NOT NULL,
                    timestamp REAL NOT NULL, PRIMARY KEY(symbol, mode)
                );
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL UNIQUE,
                    symbol TEXT NOT NULL, kind TEXT NOT NULL, threshold TEXT NOT NULL,
                    price TEXT NOT NULL, timestamp REAL NOT NULL, created REAL NOT NULL,
                    mode TEXT NOT NULL, delivery TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rule_validations (
                    id INTEGER PRIMARY KEY, created REAL NOT NULL,
                    symbol TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL,
                    request TEXT NOT NULL, summary TEXT NOT NULL, result TEXT NOT NULL
                );
            """)
            for table, fields in {
                'holdings': [('average_currency', "TEXT NOT NULL DEFAULT ''"), ('average_estimated', 'INTEGER NOT NULL DEFAULT 0'), ('archived', 'INTEGER NOT NULL DEFAULT 0')],
                'rules': [('config', "TEXT NOT NULL DEFAULT ''"), ('rearmed_from', 'INTEGER'), ('group_id', "TEXT NOT NULL DEFAULT ''")],
                'quotes': [('received_at', 'REAL NOT NULL DEFAULT 0'),
                           ('eligible', 'INTEGER NOT NULL DEFAULT 1'), ('source', "TEXT NOT NULL DEFAULT 'legacy'")],
                'alerts': [('received_at', 'REAL NOT NULL DEFAULT 0'), ('source', "TEXT NOT NULL DEFAULT 'legacy'"),
                           ('details', "TEXT NOT NULL DEFAULT ''")]
            }.items():
                columns = db.columns(table)
                for name, definition in fields:
                    if name not in columns:
                        db.execute('ALTER TABLE ' + table + ' ADD COLUMN ' + name + ' ' + definition)
            for row in db.execute("SELECT symbol FROM holdings WHERE average_currency=''").fetchall():
                db.execute('UPDATE holdings SET average_currency=? WHERE symbol=?', (BY_SYMBOL[row['symbol']]['currency'], row['symbol']))
        self.paper = Paper(self.database)
        self.feedback = Feedback(self.database)

    @property
    def mode(self):
        return 'test' if self.demo else 'market'

    def db(self):
        return self.database.connect()

    def clear_holding_financials(self):
        """Portfolio is a stock selection list, independent of simulated trading."""
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE holdings SET average=NULL,quantity=NULL,average_currency='',average_estimated=0 "
                       "WHERE average IS NOT NULL OR quantity IS NOT NULL OR average_currency!='' OR average_estimated!=0")
            # Existing percentage alerts already have a fixed target price. Preserve
            # that price and delivery history instead of depending on deleted averages.
            db.execute("UPDATE rules SET kind=CASE WHEN kind='stop' THEN 'below' ELSE 'above' END, "
                       "value=threshold WHERE kind IN ('stop','profit')")

    def save_symbols(self, rows):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            raise ValueError('종목을 1~100개 확인해 주세요.')
        symbols = [supported_symbol(row.get('symbol')) if isinstance(row, dict) else supported_symbol(None) for row in rows]
        if len(symbols) != len(set(symbols)):
            raise ValueError('같은 종목이 중복되었습니다.')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            existing = {row[0] for row in db.execute('SELECT symbol FROM holdings WHERE archived=0')}
            if len(existing | set(symbols)) > 100:
                raise ValueError('등록 종목은 계정당 최대 100개입니다.')
            # Ignore legacy browser payload amounts; never reintroduce removed data.
            db.executemany('INSERT INTO holdings(symbol,name,average,quantity,average_currency,average_estimated,archived) '
                           "VALUES(?,?,NULL,NULL,'',0,0) ON CONFLICT(symbol) DO UPDATE SET "
                           "name=excluded.name,average=NULL,quantity=NULL,average_currency='',average_estimated=0,archived=0",
                           [(symbol, STOCKS[symbol]) for symbol in symbols])

    def save_holdings(self, rows):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
            raise ValueError('종목을 1~50개 확인해 주세요.')
        validated = []
        symbols = set()
        with closing(self.db()) as db:
            prior={r['symbol']:dict(r) for r in db.execute('SELECT * FROM holdings')}
        for row in rows:
            symbol = supported_symbol(row['symbol'])
            name = STOCKS[symbol]
            if symbol in symbols:
                raise ValueError('같은 종목이 중복되었습니다.')
            symbols.add(symbol)
            old=prior.get(symbol)
            same_average=bool(old and str(row.get('average') or '')==str(old['average'] or ''))
            currency=row.get('average_currency') or (old['average_currency'] if same_average else BY_SYMBOL[symbol]['currency'])
            if old and old['average_currency']!=BY_SYMBOL[symbol]['currency'] and not same_average and 'average_currency' not in row:
                raise ValueError('평균 매수가의 통화 정보가 필요합니다. 페이지를 새로고침한 뒤 수정해 주세요.')
            if currency not in ('KRW','USD') or row.get('average_estimated',False) not in (False,True,0,1):
                raise ValueError('평균 매수가의 통화를 확인하세요.')
            validated.append((symbol, name, number(row.get('average'), '평균 매수가', True),
                              number(row.get('quantity'), '수량', True),currency,int(bool(row.get('average_estimated',old['average_estimated'] if same_average else False)))))
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            existing = {row[0] for row in db.execute('SELECT symbol FROM holdings WHERE archived=0')}
            if len(existing | symbols) > 50:
                raise ValueError('보유 종목은 계정당 최대 50개입니다.')
            db.executemany('INSERT INTO holdings(symbol,name,average,quantity,average_currency,average_estimated,archived) VALUES(?,?,?,?,?,?,0) ON CONFLICT(symbol) DO UPDATE SET '
                           'name=excluded.name, average=excluded.average, quantity=excluded.quantity,average_currency=excluded.average_currency,average_estimated=excluded.average_estimated,archived=0', validated)

    def remove_holding(self, symbol):
        symbol = supported_symbol(symbol)
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone():
                raise ValueError('보유 종목 목록에 없는 종목이에요.')
            if db.execute('SELECT 1 FROM rules WHERE symbol=? AND enabled=1', (symbol,)).fetchone():
                raise ValueError('감시 중인 이전 알림 규칙이 있어 제외할 수 없어요. 먼저 해당 규칙을 중지해 주세요.')
            if db.execute(
                'SELECT 1 FROM paper_positions p JOIN paper_strategies s ON s.id=p.strategy_id '
                'WHERE p.symbol=? AND (s.enabled=1 OR s.active_slot=1)',
                (symbol,),
            ).fetchone():
                raise ValueError('감시 중인 룰이나 가상 매매가 있어 제외할 수 없어요. 먼저 해당 룰을 중지해 주세요.')
            db.execute('UPDATE holdings SET archived=1 WHERE symbol=?', (symbol,))
        return dict(symbol=symbol, removed=True)

    def save_rule(self, data):
        symbol, kind = supported_symbol(data['symbol']), data['kind']
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            holding = db.execute('SELECT * FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone()
            if not holding:
                raise ValueError('보유 종목을 먼저 등록하세요.')
            config = ''
            if kind == 'indicators':
                if self.demo or not callable(getattr(type(self.market), 'indicator_snapshot', None)):
                    raise ValueError('실제 일봉 시세가 연결된 앱에서 지표 규칙을 등록할 수 있습니다.')
                config = json.dumps(validate_config(data.get('config')), allow_nan=False)
                value = threshold = 0
            else:
                value, threshold = rule_values(data, holding)
            if db.execute('SELECT count(*) FROM rules WHERE enabled=1').fetchone()[0] >= 100:
                raise ValueError('활성 룰은 최대 100개입니다.')
            db.execute('INSERT INTO rules(symbol,kind,value,threshold,created,mode,config) VALUES(?,?,?,?,?,?,?)',
                       (symbol, kind, str(value), str(threshold), time.time(), self.mode, config))

    def save_rule_batch(self, data):
        """Validate the entire selection before inserting; retries skip active duplicates."""
        symbols = data.get('symbols')
        if (not isinstance(symbols, list) or not 1 <= len(symbols) <= 50
                or any(not isinstance(s, str) for s in symbols) or len(set(symbols)) != len(symbols)):
            raise ValueError('서로 다른 보유 종목을 1~50개 선택하세요.')
        symbols = [supported_symbol(s) for s in symbols]
        if len(set(symbols)) != len(symbols):
            raise ValueError('같은 종목이 중복 선택되었습니다.')
        kind = data.get('kind')
        if not isinstance(kind, str) or kind not in TYPES:
            raise ValueError('알림 조건을 선택하세요.')
        config = ''
        if kind == 'indicators':
            if self.demo or not callable(getattr(type(self.market), 'indicator_snapshot', None)):
                raise ValueError('실제 일봉 시세가 연결된 앱에서 지표 규칙을 등록할 수 있습니다.')
            config = json.dumps(validate_config(data.get('config')), sort_keys=True, allow_nan=False)
        if kind in ('above', 'below') and len({BY_SYMBOL[s]['currency'] for s in symbols}) > 1:
            raise ValueError('목표가를 일괄 등록할 때는 같은 통화의 종목을 선택하세요. 국내·미국을 함께 선택하려면 지표나 손익률을 사용하세요.')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            prepared, missing_average = [], []
            for symbol in symbols:
                holding = db.execute('SELECT * FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone()
                if not holding:
                    raise ValueError('선택한 종목이 내 포트폴리오에 없습니다. 종목 목록을 다시 확인하세요.')
                if kind in ('stop', 'profit') and not holding['average']:
                    missing_average.append(holding['name'])
                    continue
                value, threshold = (0, 0) if kind == 'indicators' else rule_values(data, holding)
                prepared.append((symbol,kind,str(value),str(threshold),config))
            if missing_average:
                raise ValueError('평균 매수가를 먼저 입력해 주세요: ' + ', '.join(missing_average) + '. 이번 선택은 모두 등록하지 않았습니다.')
            existing = set()
            for row in db.execute('SELECT symbol,kind,value,threshold,config FROM rules WHERE enabled=1 AND mode=?', (self.mode,)):
                normalized = json.dumps(validate_config(json.loads(row['config'])),sort_keys=True,allow_nan=False) if row['kind']=='indicators' else ''
                existing.add((row['symbol'],row['kind'],Decimal(row['value']),Decimal(row['threshold']),normalized))
            pending, skipped = [], []
            for row in prepared:
                key = (row[0],row[1],Decimal(row[2]),Decimal(row[3]),row[4])
                if key in existing:
                    skipped.append(row[0])
                else:
                    pending.append(row)
            if db.execute('SELECT count(*) FROM rules WHERE enabled=1').fetchone()[0] + len(pending) > 100:
                raise ValueError('활성 룰은 계정당 최대 100개입니다. 이번 선택은 모두 등록하지 않았습니다.')
            created = []
            now = time.time()
            group_id = str(uuid.uuid4())
            for symbol,kind,value,threshold,config in pending:
                row = db.execute('INSERT INTO rules(symbol,kind,value,threshold,created,mode,config,group_id) VALUES(?,?,?,?,?,?,?,?) RETURNING id',
                                 (symbol,kind,value,threshold,now,self.mode,config,group_id)).fetchone()
                created.append(dict(id=row[0],symbol=symbol))
        return dict(created=created,skipped=skipped)

    def cancel_rule_batch(self, data):
        ids=data.get('ids')
        if not isinstance(ids,list) or not 1 <= len(ids) <= 50 or any(type(i) is not int or i < 1 for i in ids) or len(set(ids))!=len(ids):
            raise ValueError('중지할 규칙 묶음을 확인하세요.')
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            rows=[db.execute('SELECT id,mode FROM rules WHERE id=?',(i,)).fetchone() for i in ids]
            if any(not r or r['mode']!=self.mode for r in rows):
                raise ValueError('이 계정에 등록된 규칙만 중지할 수 있어요.')
            db.executemany('UPDATE rules SET enabled=0 WHERE id=?',[(i,) for i in ids])

    def indicator_data(self, symbol):
        symbol = supported_symbol(symbol)
        with closing(self.db()) as db:
            if not db.execute('SELECT 1 FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone():
                raise ValueError('보유 종목을 먼저 등록하세요.')
        if self.demo or not callable(getattr(type(self.market), 'indicator_snapshot', None)):
            raise ValueError('실제 일봉 시세를 연결해 주세요.')
        return self.market.indicator_snapshot(symbol)

    def rearm_rule(self, rule_id):
        if type(rule_id) is not int or rule_id <= 0:
            raise ValueError('다시 감시할 규칙을 선택하세요.')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            rule = db.execute('SELECT * FROM rules WHERE id=?', (rule_id,)).fetchone()
            if not rule or rule['mode'] != self.mode:
                raise ValueError('이 계정의 현재 모드에서 등록한 규칙만 다시 감시할 수 있습니다.')
            if rule['enabled']:
                raise ValueError('이미 감시 중인 규칙입니다.')
            prior = db.execute('SELECT id FROM rules WHERE rearmed_from=?', (rule_id,)).fetchone()
            if prior:
                return prior['id']  # A retry or double-click cannot create duplicate subscriptions.
            if db.execute('SELECT count(*) FROM rules WHERE enabled=1').fetchone()[0] >= 100:
                raise ValueError('활성 룰은 최대 100개입니다.')
            holding = db.execute('SELECT * FROM holdings WHERE symbol=? AND archived=0', (rule['symbol'],)).fetchone()
            if not holding:
                raise ValueError('보유 종목을 먼저 등록하세요.')
            if rule['kind'] == 'indicators':
                if self.demo or not callable(getattr(type(self.market), 'indicator_snapshot', None)):
                    raise ValueError('실제 일봉 시세를 연결해 주세요.')
                config = json.dumps(validate_config(json.loads(rule['config'])), allow_nan=False)
                value = threshold = '0'
            else:
                value, threshold = rule_values(dict(kind=rule['kind'], value=rule['value']), holding)
                config = ''
            cached = db.execute('SELECT timestamp FROM quotes WHERE symbol=? AND mode=? AND source=?',
                                (rule['symbol'], self.mode, self.source)).fetchone()
            last_quote = max(rule['last_quote'], cached['timestamp'] if cached else 0)
            return db.execute('INSERT INTO rules(symbol,kind,value,threshold,created,mode,config,rearmed_from,last_quote) '
                              'VALUES(?,?,?,?,?,?,?,?,?) RETURNING id',
                              (rule['symbol'], rule['kind'], str(value), str(threshold), time.time(),
                               self.mode, config, rule_id, last_quote)).fetchone()[0]

    def preview_indicators(self, data):
        symbol = supported_symbol(data['symbol'])
        self.indicator_data(symbol)
        config = validate_config(data.get('config'))
        bars = self.market.daily_history(symbol)
        if not bars:
            raise ValueError('일봉을 준비하고 있어요. 잠시 후 다시 확인해 주세요.')
        from datetime import date, timedelta
        cutoff = (date.fromisoformat(bars[-1]['day']) - timedelta(days=90)).isoformat()
        points = [dict(row, matched=matches(config, row)) for row in calculate_series(bars) if row['day'] >= cutoff]
        result = dict(symbol=symbol, name=STOCKS[symbol], description=describe(config), config=config,
                    points=points, first_alert=next((i for i, row in enumerate(points) if row['matched'] is True), None),
                    evaluated=sum(row['matched'] is not None for row in points),
                    matched_days=sum(row['matched'] is True for row in points), source='market')
        return self.record_validation(dict(symbol=symbol,kind='indicators',config=config,source='market'), result)

    def record_validation(self, request, result):
        """Store the exact successful result; later price or holding edits cannot rewrite it."""
        result = dict(result,provider_id=self.source)
        points = result['points']
        first = result['first_alert']
        summary = dict(name=result['name'], description=result.get('description', ''),
                       threshold=result.get('threshold'), evaluated=result['evaluated'],
                       matched_days=result['matched_days'],
                       first_day=(points[first].get('day') or points[first].get('date')) if first is not None else None,
                       start=(points[0].get('day') or points[0].get('date')) if points else None,
                       end=(points[-1].get('day') or points[-1].get('date')) if points else None,
                       engine='daily-close-v1')
        with closing(self.db()) as db, db:
            row_id = db.execute('INSERT INTO rule_validations(created,symbol,kind,source,request,summary,result) '
                                'VALUES(?,?,?,?,?,?,?) RETURNING id',
                                (time.time(), request['symbol'], request['kind'], request['source'],
                                 json.dumps(request,allow_nan=False),json.dumps(summary,allow_nan=False),
                                 json.dumps(result,allow_nan=False))).fetchone()[0]
        return dict(result, validation_id=row_id)

    def validation_history(self, before=None):
        if before is not None and (type(before) is not int or not 0 < before < 2**63):
            raise ValueError('검증 기록의 페이지를 확인하세요.')
        with closing(self.db()) as db:
            total = db.execute('SELECT count(*) FROM rule_validations').fetchone()[0]
            query = 'SELECT id,created,symbol,kind,source,request,summary FROM rule_validations'
            rows = db.execute(query + (' WHERE id<?' if before else '') + ' ORDER BY id DESC LIMIT 21',
                              (before,) if before else ()).fetchall()
        items = [dict(row) for row in rows[:20]]
        for row in items:
            row['request'],row['summary'] = json.loads(row['request']),json.loads(row['summary'])
        return dict(items=items,total=total,next_before=items[-1]['id'] if len(rows)>20 else None)

    def validation_detail(self, row_id):
        if type(row_id) is not int or not 0 < row_id < 2**63:
            raise ValueError('확인할 검증 기록을 선택하세요.')
        with closing(self.db()) as db:
            row = db.execute('SELECT id,created,request,summary,result FROM rule_validations WHERE id=?',(row_id,)).fetchone()
        if not row:
            raise ValueError('이 계정의 검증 기록을 찾지 못했습니다.')
        return dict(id=row['id'],created=row['created'],request=json.loads(row['request']),
                    summary=json.loads(row['summary']),result=json.loads(row['result']))

    def evaluate_indicators(self, symbol, snapshot):
        observed, received = snapshot['as_of'], snapshot['received_at']
        now = time.time()
        if (snapshot.get('source') != self.source or not all(math.isfinite(value) for value in (observed, received))
                or not 0 < observed <= received <= now + 60 or now - received > 1800 or now - observed > 6 * 3600):
            return
        price = number(snapshot['price'], '종가')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            rules = db.execute("SELECT * FROM rules WHERE symbol=? AND kind='indicators' AND mode=? "
                               'AND enabled=1 AND created<=? AND last_quote<?', (symbol, self.mode, observed, observed)).fetchall()
            for rule in rules:
                config = validate_config(json.loads(rule['config']))
                reached = matches(config, snapshot)
                if reached is None:
                    continue
                db.execute('UPDATE rules SET last_quote=?,enabled=? WHERE id=?', (observed, int(not reached), rule['id']))
                if reached:
                    details = json.dumps(dict(description=describe(config), readings=readings(config, snapshot),
                                              config=config, snapshot=snapshot), allow_nan=False)
                    db.execute('INSERT INTO alerts(rule_id,symbol,kind,threshold,price,timestamp,created,mode,delivery,received_at,source,details) '
                               'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (rule['id'], symbol, 'indicators', '0', price, observed,
                               now, self.mode, 'pending' if self.mail_enabled else 'app', received, self.source, details))

    def preview_rule(self, data):
        symbol, kind = supported_symbol(data['symbol']), data['kind']
        source = data['source']
        if source not in ('market', 'sample'):
            raise ValueError('시세 종류를 선택하세요.')
        with closing(self.db()) as db:
            holding = db.execute('SELECT * FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone()
        if not holding:
            raise ValueError('보유 종목을 먼저 등록하세요.')
        _, threshold = rule_values(data, holding)
        if source == 'market' and self.demo:
            raise ValueError('실제 시세 공급처를 연결해 주세요.')
        history = self.market.history(symbol) if source == 'market' else sample_history(symbol)
        points = [dict(date=day, price=price) for day, price in history]
        first_alert = next((i for i, point in enumerate(points)
                            if condition_reached(kind, Decimal(point['price']), threshold)), None)
        result = dict(symbol=symbol, name=holding['name'], kind=kind, threshold=str(threshold),
                    points=points, first_alert=first_alert, source=source,
                    evaluated=len(points), matched_days=sum(condition_reached(kind,Decimal(point['price']),threshold) for point in points),
                    provider=getattr(self.market, 'name', '시장 시세'))
        return self.record_validation(dict(symbol=symbol,kind=kind,value=str(data['value']),threshold=str(threshold),source=source),result)

    def evaluate(self, symbol, quote):
        observed = quote['timestamp']
        received = quote.get('received_at', observed)
        eligible = quote.get('eligible', True)
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT timestamp,source FROM quotes WHERE symbol=? AND mode=?',
                               (symbol, self.mode)).fetchone()
            if prior and prior['source'] == self.source and prior['timestamp'] > observed:
                return
            if prior and prior['source'] != self.source:
                db.execute('UPDATE rules SET last_quote=0 WHERE symbol=? AND mode=? AND enabled=1',
                           (symbol, self.mode))
            db.execute('INSERT INTO quotes(symbol,mode,price,timestamp,received_at,eligible,source) '
                       'VALUES(?,?,?,?,?,?,?) ON CONFLICT(symbol,mode) DO UPDATE SET '
                       'price=excluded.price,timestamp=excluded.timestamp,received_at=excluded.received_at,'
                       'eligible=excluded.eligible,source=excluded.source', (symbol, self.mode, quote['price'], observed, received,
                                                int(eligible), self.source))
            if not eligible:
                return
            rules = db.execute("SELECT * FROM rules WHERE symbol=? AND mode=? AND kind!='indicators' AND enabled=1 AND created<=? AND last_quote<?",
                               (symbol, self.mode, received, observed)).fetchall()
            for rule in rules:
                price, threshold = map(Decimal, (quote['price'], rule['threshold']))
                reached = condition_reached(rule['kind'], price, threshold)
                db.execute('UPDATE rules SET last_quote=?, enabled=? WHERE id=?', (observed, int(not reached), rule['id']))
                if reached:
                    db.execute('INSERT INTO alerts(rule_id,symbol,kind,threshold,price,timestamp,created,mode,delivery,received_at,source) '
                               'VALUES(?,?,?,?,?,?,?,?,?,?,?)', (rule['id'], symbol, rule['kind'], rule['threshold'],
                               str(price), observed, time.time(), self.mode, 'pending' if self.mail_enabled else 'app',
                               received, self.source))

    def deliver(self):
        if not self.mail_enabled:
            return
        with closing(self.db()) as db:
            while True:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    alert = db.execute("SELECT * FROM alerts WHERE mode='market' AND delivery='pending' ORDER BY id LIMIT 1").fetchone()
                    if not alert:
                        break
                    db.execute("UPDATE alerts SET delivery='sending' WHERE id=?", (alert['id'],))
                try:
                    message = EmailMessage()
                    message['From'], message['To'] = self.smtp['from'], self.smtp['to']
                    message['Subject'] = f"Fintech Sandbox | {alert['symbol']} {TYPES[alert['kind']]} 조건 충족"
                    message.set_content(f"관측 가격 {alert['price']} / 기준 {alert['threshold']}\n"
                                        "사용자가 등록한 조건에 도달했습니다. 앱에서 기록을 확인하세요.")
                    with smtplib.SMTP_SSL(self.smtp['host'], int(self.smtp['port'] or 465),
                                          timeout=15, context=ssl.create_default_context()) as smtp:
                        smtp.login(self.smtp['user'], self.smtp['password'])
                        smtp.send_message(message)
                    status = 'sent'
                except (OSError, ValueError, smtplib.SMTPException):
                    status = 'failed'
                with db:
                    db.execute('UPDATE alerts SET delivery=? WHERE id=?', (status, alert['id']))

    def poll(self):
        if self.demo:
            raise ValueError('시세 키가 연결되면 시세를 조회할 수 있습니다.')
        if not self.lock.acquire(blocking=False):
            raise ValueError('시세를 확인 중입니다.')
        try:
            with closing(self.db()) as db:
                symbols = [r[0] for r in db.execute("SELECT DISTINCT symbol FROM rules WHERE enabled=1 AND mode='market'")]
            failures = []
            errors = {}
            skipped = []
            for symbol in symbols:
                try:
                    quote = self.market.quote(symbol)
                    quote['price'] = number(quote['price'], '시세')
                    self.evaluate(symbol, quote)
                    if not quote.get('eligible', True):
                        skipped.append(symbol)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    failures.append(symbol)
                    errors[symbol] = str(error) if isinstance(error, ValueError) else '시세 응답을 확인할 수 없습니다.'
            self.deliver()
            self.last_check = dict(timestamp=time.time(), checked=len(symbols) - len(failures),
                                   failures=failures, errors=errors, skipped=skipped)
            return self.last_check
        finally:
            self.lock.release()

    def state(self):
        with closing(self.db()) as db:
            result = {}
            for table in ('holdings', 'rules', 'alerts', 'quotes'):
                query = 'SELECT * FROM ' + table
                if table == 'holdings':
                    query = 'SELECT * FROM holdings WHERE archived=0'
                if table == 'rules':
                    query = 'SELECT rules.*,EXISTS(SELECT 1 FROM alerts WHERE alerts.rule_id=rules.id) AS fulfilled FROM rules'
                if table == 'alerts':
                    query += ' ORDER BY id DESC LIMIT 100'
                result[table] = [dict(row) for row in db.execute(query)]
        for rule in result['rules']:
            rule['config'] = json.loads(rule['config']) if rule['config'] else None
            rule['description'] = describe(rule['config']) if rule['config'] else ''
        for alert in result['alerts']:
            alert['details'] = json.loads(alert['details']) if alert['details'] else None
        return dict(result, mode=self.mode, mail=self.mail_enabled, last_check=self.last_check,
                    provider=getattr(self.market, 'name', '테스트 가격'), provider_id=self.source)

    def weekly_report(self, now=None):
        now = time.time() if now is None else now
        start = now-7*86400
        with closing(self.db()) as db:
            holdings = db.execute('SELECT count(*) FROM holdings WHERE archived=0').fetchone()[0]
            active = db.execute('SELECT count(*) FROM rules WHERE enabled=1').fetchone()[0]
            new_rules = db.execute('SELECT count(*) FROM rules WHERE created>=?',(start,)).fetchone()[0]
            alerts = db.execute("SELECT count(*) FROM alerts WHERE created>=? AND mode='market'",(start,)).fetchone()[0]
        return dict(created=now,period_start=start,period_end=now,holdings=holdings,active_rules=active,new_rules=new_rules,alerts=alerts)


def read_image(content):
    if content.startswith(b'\x89PNG\r\n\x1a\n'):
        suffix = '.png'
    elif content.startswith(b'\xff\xd8\xff'):
        suffix = '.jpg'
    else:
        raise ValueError('PNG 또는 JPG 캡처를 선택하세요.')
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory) / ('capture' + suffix)
        file.write_bytes(content)
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                                 str(ROOT/'ocr.ps1'), '-Path', str(file)], capture_output=True, timeout=40)
    if result.returncode:
        raise ValueError('캡처를 읽을 수 없습니다. 선명한 PNG 또는 JPG로 다시 시도하세요.')
    text = result.stdout.decode('utf-8').strip()
    return {'text': text, 'rows': candidates(text)}


class Handler(BaseHTTPRequestHandler):
    server_version = 'Sandbox'
    sys_version = ''

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format, *args):
        # Do not log request paths, user identifiers, cookies or request bodies.
        pass

    def send_data(self, status, body, content_type, cache_control='no-store',retry_after=60):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', cache_control)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        if content_type.startswith('text/html'):
            # Browsers normalize HTML newlines before checking inline CSP hashes.
            normalized = body.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
            script = re.search(rb'<script>(.*?)</script>', normalized, re.S).group(1)
            style = re.search(rb'<style>(.*?)</style>', normalized, re.S).group(1)
            script_hash = b64encode(sha256(script).digest()).decode()
            style_hash = b64encode(sha256(style).digest()).decode()
            self.send_header('Content-Security-Policy',
                f"default-src 'none'; script-src 'self' 'wasm-unsafe-eval' 'sha256-{script_hash}'; "
                f"style-src 'sha256-{style_hash}'; style-src-attr 'unsafe-inline'; "
                "connect-src 'self'; worker-src 'self'; manifest-src 'self'; img-src 'self' blob:; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        if self.server.public_origin:
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
        if status in (429,503):
            self.send_header('Retry-After', str(retry_after))
        if getattr(self, 'session_cookie', None):
            self.send_header('Set-Cookie', self.session_cookie)
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, data, status=200,retry_after=60):
        self.send_data(status, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8',retry_after=retry_after)

    def send_asset(self, path, content_type):
        # Stream OCR binaries so concurrent phone downloads do not each retain
        # several megabytes inside the small hosted Python process.
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(path.stat().st_size))
        self.send_header('Cache-Control', 'public, max-age=86400')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.end_headers()
        with path.open('rb') as source:
            shutil.copyfileobj(source, self.wfile, length=65536)

    def valid_host(self):
        if self.server.public_origin:
            return self.headers.get('Host') == urlsplit(self.server.public_origin).netloc
        port = self.server.server_port
        return self.headers.get('Host') in (f'localhost:{port}', f'127.0.0.1:{port}')

    def token(self):
        try:
            cookie = SimpleCookie(self.headers.get('Cookie', ''))
        except CookieError:
            return ''
        return cookie['sandbox_session'].value if 'sandbox_session' in cookie else ''

    def set_session(self, token, max_age):
        self.session_cookie = f'sandbox_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}'
        if self.server.public_origin:
            self.session_cookie += '; Secure'

    def do_GET(self):
        try:
            self.read_request()
        except PortfolioBusy:
            self.reply({'error':'내 투자 정보를 준비 중입니다. 잠시 기다려 주세요.','code':'PORTFOLIO_BUSY'},503,retry_after=3)
        except DATABASE_ERRORS + (OSError,):
            self.reply({'error': '데이터 저장소에 연결하지 못했습니다. 잠시 후 다시 시도하세요.'}, 503)

    def read_request(self):
        # Social platforms append tracking queries (UTM/fbclid) to shared links.
        # Route by the path only; keep the original request target untouched.
        path = self.path.partition('?')[0]
        if path == '/healthz':
            try:
                self.server.accounts.database.health()
            except DATABASE_ERRORS + (OSError,):
                return self.reply({'ok': False}, 503)
            if not all(worker.state()['healthy'] for worker in self.server.workers):
                return self.reply({'ok': False}, 503)
            return self.reply({'ok': True, 'storage': 'postgresql'
                               if self.server.accounts.database.remote else 'sqlite'})
        if not self.valid_host():
            return self.reply({'error': '허용되지 않은 주소입니다.'}, 403)
        read_kind='read' if path.startswith('/api/') else 'asset'
        if not self.server.limits.allow((read_kind, self.client_address[0]), 600, 60):
            return self.reply({'error': '요청이 많습니다. 잠시 후 다시 시도하세요.'}, 429)
        if path == '/':
            self.send_data(200, (ROOT/'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path in ('/sw.js', '/manifest.webmanifest', '/icon.svg', '/quest-scene.svg', '/capture.js', '/capture_image.js', '/push_recovery.js', '/charts.js', '/rule_replay.js', '/usage.js',
                            '/research.js', '/beginner.js', '/apple-touch-icon-v2.png', '/icon-192-v2.png', '/icon-512-v2.png'):
            mime = {'/sw.js': 'text/javascript; charset=utf-8',
                    '/manifest.webmanifest': 'application/manifest+json', '/icon.svg': 'image/svg+xml',
                    '/quest-scene.svg': 'image/svg+xml',
                    '/capture.js': 'text/javascript; charset=utf-8',
                    '/capture_image.js': 'text/javascript; charset=utf-8',
                    '/usage.js': 'text/javascript; charset=utf-8',
                    '/push_recovery.js': 'text/javascript; charset=utf-8',
                    '/charts.js': 'text/javascript; charset=utf-8',
                    '/rule_replay.js': 'text/javascript; charset=utf-8',
                    '/research.js': 'text/javascript; charset=utf-8',
                    '/beginner.js': 'text/javascript; charset=utf-8',
                    '/apple-touch-icon-v2.png': 'image/png', '/icon-192-v2.png': 'image/png',
                    '/icon-512-v2.png': 'image/png'}
            self.send_data(200, (ROOT / path[1:]).read_bytes(), mime[path])
        elif path in OCR_ASSETS:
            self.send_asset(ROOT / path[1:], OCR_ASSETS[path])
        elif path == '/api/catalog':
            stocks = self.server.market.catalog() if isinstance(self.server.market, SharedMarket) else list(CATALOG)
            self.reply(dict(stocks=stocks, interval=INTERVAL, total=len(stocks),
                            signal_builder_ready=True,
                            signal_trend_ready=True,
                            trade_rule_ready=True,
                            personal_trade_ready=True,
                            ready=sum(row.get('price') is not None for row in stocks),
                            indicators_ready=sum(bool(row.get('indicators_ready')) for row in stocks)))
        elif path == '/api/session':
            user = self.server.accounts.session(self.token())
            self.reply({'username': user['username'] if user else None,'expires':user['expires'] if user else None})
        elif path == '/api/capture-quota':
            user = self.server.accounts.session(self.token())
            if not user:
                return self.reply({'error': '로그인해 주세요.'}, 401)
            self.reply(self.server.vision.state(user['id']))
        elif path == '/api/research':
            user=self.server.accounts.session(self.token())
            if not user:return self.reply({'error':'로그인해 주세요.'},401)
            from urllib.parse import parse_qs
            query=parse_qs(urlsplit(self.path).query)
            try:result=self.server.research.snapshot(query.get('symbol',['005930'])[0])
            except ValueError:return self.reply({'error':'지원 종목을 선택해 주세요.'},400)
            result['analysis']=self.server.research_signals.snapshot(result['symbol'])
            result['signal_preferences']=self.server.research_signals.preference(user['id'])
            result['collector']=self.server.research_worker.state() if getattr(self.server,'research_worker',None) else dict(healthy=False)
            result['analysis_workers']={name:getattr(self.server,attribute).state() for name,attribute in
                [('signals','research_signal_worker'),('outcomes','research_outcome_worker')] if hasattr(self.server,attribute)}
            self.reply(result)
        elif path == '/api/state':
            user = self.server.accounts.session(self.token())
            if not user:
                return self.reply({'error': '로그인해 주세요.'}, 401)
            result = self.server.portfolio(user['id']).state()
            if isinstance(self.server.market, SharedMarket):
                result.update(self.server.market.view(row['symbol'] for row in result['holdings']))
            result['interval'] = INTERVAL
            result['push'] = self.server.push.state(user['id'], self.token())
            result['push']['alerts'] = self.server.push.alert_states(user['id'], [row['id'] for row in result['alerts']])
            report=self.server.accounts.setting('rule-diagnostic-'+str(user['id']))
            if report:report['delivery']=self.server.push.alert_states(user['id'],report.get('alert_ids',[]),include_tests=True)
            result['rule_diagnostic']=report
            result['capture_ai'] = self.server.vision.state(user['id'])
            result['account'] = dict(expires=user['expires'],weekly_report=self.server.accounts.setting(f"weekly-report-{user['id']}"))
            result['monitoring'] = {worker.name: worker.state() for worker in self.server.workers}
            if isinstance(self.server.market, SharedMarket):
                result['rule_monitoring']=self.server.market.rule_states(result['rules'],result['alerts'],result['monitoring'])
            result['paper'] = self.server.portfolio(user['id']).paper.state()
            self.server.attach_paper_live(result['paper'])
            if result['paper'].get('events'):
                result['paper']['push'] = self.server.push.alert_states(user['id'],[PUSH_BASE+e['id'] for e in result['paper']['events']])
            self.reply(result)
        else:
            self.reply({'error': '페이지가 없습니다.'}, 404)

    def do_POST(self):
        if (not self.valid_host() or self.headers.get('X-Sandbox-Request') != '1'
                or self.headers.get('Origin') not in
                (None, self.server.public_origin or 'http://' + self.headers.get('Host', ''))):
            return self.reply({'error': '허용되지 않은 요청입니다.'}, 403)
        try:
            request_key=('read',self.client_address[0]) if self.path in READ_ONLY_POSTS else 'writes'
            if not self.server.limits.allow(request_key,600 if self.path in READ_ONLY_POSTS else 300,60):
                return self.reply({'error': '요청이 많습니다. 잠시 후 다시 시도하세요.'}, 429)
            if self.path == '/api/logout':
                self.server.accounts.logout(self.token())
                self.set_session('', 0)
                return self.reply({'ok': True})
            auth_route = self.path in ('/api/login', '/api/signup')
            user = None if auth_route else self.server.accounts.session(self.token())
            if not auth_route and not user:
                return self.reply({'error': '로그인해 주세요.'}, 401)
            length = int(self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
                raise ValueError('요청 형식을 확인하세요.')
            limit = 8_000_000 if self.path == '/api/ocr' else 1_200_000 if self.path == '/api/capture-image' else 64_000
            if not 0 < length <= limit:
                raise ValueError('파일 또는 요청 크기를 확인하세요. 캡처는 최대 8MB입니다.')
            if self.path in ('/api/capture-ai','/api/capture-image'):
                image_route=self.path=='/api/capture-image'
                if self.headers.get('X-AI-Consent') != (IMAGE_CONSENT_VERSION if image_route else CONSENT_VERSION):
                    return self.reply({'error': 'Google Gemini로 '+('이미지를' if image_route else '종목명 후보를')+' 전송하는 데 먼저 동의해 주세요.'}, 400)
                if not self.server.vision.enabled:
                    return self.reply({'error': 'AI 분석 연결을 준비 중입니다. 기본 OCR을 이용해 주세요.'}, 503)
                if not self.server.vision.slot.acquire(blocking=False):
                    # Drain only this already size-checked upload without retaining it.
                    # Otherwise closing a socket with an unread body can hide 429
                    # behind a TCP reset. No image decode/quota/provider call occurs.
                    remaining=length
                    while remaining:
                        chunk=self.rfile.read(min(8192,remaining))
                        if not chunk:break
                        remaining-=len(chunk)
                    return self.reply({'error':'다른 캡처를 분석 중입니다. 잠시 기다려 주세요.','code':'AI_BUSY'},429,retry_after=3)
                try:
                    try:
                        analyze=self.server.vision.analyze_image if image_route else self.server.vision.analyze
                        return self.reply(analyze(user['id'], json.loads(self.rfile.read(length))))
                    except CaptureLimit as error:
                        return self.reply({'error': str(error),'code':'AI_LIMIT'}, 429)
                finally:
                    self.server.vision.slot.release()
            content = self.rfile.read(length)
            if self.path == '/api/ocr':
                if self.server.public_origin:
                    return self.reply({'error': '배포판에서는 종목을 직접 입력해 주세요.'}, 400)
                return self.reply(read_image(content))
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError('입력값을 확인하세요.')
            if auth_route:
                username = data.get('username')
                if not isinstance(username, str) or len(username) > 24:
                    raise ValueError('아이디를 확인하세요.')
                identity = sha256(username.strip().lower().encode()).digest()
                if not self.server.auth_slots.acquire(blocking=False):
                    # No password attempt was performed: do not consume the
                    # per-user authentication budget while waiting for CPU.
                    return self.reply({'error':'로그인 처리 중입니다. 잠시 기다려 주세요.','code':'AUTH_BUSY'},429,retry_after=5)
                try:
                    if not self.server.limits.allow('auth', 60, 60):
                        return self.reply({'error': '로그인 요청이 많습니다. 잠시 후 다시 시도하세요.'}, 429)
                    if not self.server.limits.allow(('auth-user', identity), 10, 300):
                        return self.reply({'error': '잠시 후 다시 로그인하세요.'}, 429)
                    result = self.server.accounts.authenticate(data['username'], data['password'], self.path == '/api/signup')
                finally:
                    self.server.auth_slots.release()
                if result is None:
                    return self.reply({'error': '아이디 또는 비밀번호를 확인하세요.'}, 401)
                username, token = result
                self.set_session(token, SESSION_SECONDS)
                return self.reply({'username': username})
            if self.path == '/api/app-open':
                if not self.server.limits.allow(('app-open', user['id']), 60, 3600):
                    return self.reply({'error': '실행 기록 요청이 많습니다.'}, 429)
                return self.reply(self.server.accounts.record_open(user['id'], data.get('id')))
            app = self.server.portfolio(user['id'])
            user_budget='read-user' if self.path in READ_ONLY_POSTS else 'write-user'
            if not self.server.limits.allow((user_budget,user['id']),60 if self.path in READ_ONLY_POSTS else 30,60):
                return self.reply({'error': '요청이 많습니다. 잠시 후 다시 시도하세요.'}, 429)
            if self.path in ('/api/check', '/api/rule-preview', '/api/indicator-preview'):
                if not self.server.limits.allow(('market-user', user['id']), 6, 60):
                    return self.reply({'error': '시세 조회는 분당 6회까지 가능합니다.'}, 429)
            if self.path == '/api/research/preferences':
                if set(data)!={'enabled'}:raise ValueError('종합 신호 알림 설정을 확인하세요.')
                return self.reply(self.server.research_signals.preference(user['id'],data['enabled']))
            if self.path == '/api/holdings':
                app.save_symbols(data['rows'])
            elif self.path == '/api/holdings/remove':
                return self.reply(app.remove_holding(data.get('symbol')))
            elif self.path == '/api/rule-feedback':
                if not self.server.limits.allow(('feedback',user['id']),20,3600):return self.reply({'error':'설문은 시간당 20회까지 보낼 수 있어요.'},429)
                return self.reply(app.feedback.save(data))
            elif self.path == '/api/chart':
                symbol=supported_symbol(data.get('symbol'))
                if not isinstance(self.server.market,SharedMarket):
                    return self.reply({'error':'서버에 저장한 실제 일봉 차트가 아직 준비되지 않았습니다.'},503)
                if not self.server.replay_slot.acquire(blocking=False):return self.reply({'error':'다른 차트를 계산 중입니다.','code':'COMPUTE_BUSY'},429,retry_after=3)
                try:
                    if not self.server.limits.allow(('chart-user',user['id']),6,60):return self.reply({'error':'차트 조회는 분당 6회까지 가능합니다.'},429)
                    bars=self.server.market.daily_history(symbol)[-750:]
                    series=[dict(point,trading_volume=bar.get('volume'),high=bar.get('high')) for point,bar in zip(calculate_series(bars),bars)]
                    return self.reply(dict(symbol=symbol,name=BY_SYMBOL[symbol]['name'],currency=BY_SYMBOL[symbol]['currency'],
                                           source=self.server.market.name,interval='1d',series=series,**chart_context(app,symbol)))
                finally:self.server.replay_slot.release()
            elif self.path == '/api/session/renew':
                self.server.accounts.renew(self.token())
                self.set_session(self.token(),SESSION_SECONDS)
            elif self.path == '/api/weekly-report':
                return self.reply(app.weekly_report())
            elif self.path == '/api/rules':
                app.save_rule(data)
            elif self.path == '/api/rules/batch':
                return self.reply(app.save_rule_batch(data))
            elif self.path == '/api/paper/replay':
                if not isinstance(self.server.market,SharedMarket):
                    return self.reply({'error':'저장된 실제 일봉이 연결되지 않았어요.'},503)
                if not self.server.replay_slot.acquire(blocking=False):
                    return self.reply({'error':'다른 차트를 계산 중입니다.','code':'COMPUTE_BUSY'},429,retry_after=3)
                try:
                    if not self.server.limits.allow(('replay-user',user['id']),4,60):return self.reply({'error':'차트 계산은 분당 4회까지 가능해요. 잠시 후 다시 확인하세요.'},429)
                    return self.reply(rule_replay(app,data.get('id'),data.get('symbol'),data.get('mode','history')))
                finally:
                    self.server.replay_slot.release()
            elif self.path == '/api/paper/draft-replay':
                if not isinstance(self.server.market,SharedMarket):raise ValueError('저장된 실제 시세가 필요해요.')
                if not self.server.replay_slot.acquire(blocking=False):return self.reply({'error':'다른 테스트를 계산 중입니다.','code':'COMPUTE_BUSY'},429,retry_after=3)
                try:
                    if not self.server.limits.allow(('replay-user',user['id']),4,60):return self.reply({'error':'과거 테스트는 분당 4회까지 실행할 수 있어요.'},429)
                    return self.reply(rule_preview(app,data.get('draft'),data.get('symbol')))
                finally:self.server.replay_slot.release()
            elif self.path == '/api/paper/presentation':
                action=data.get('action')
                if action=='start':
                    if not isinstance(self.server.market,SharedMarket):raise ValueError('저장된 실제 시세가 필요해요.')
                    if not self.server.push.state(user['id'],self.token())['subscribed']:raise ValueError('먼저 이 기기의 푸시 알림을 켜주세요.')
                    if not self.server.replay_slot.acquire(blocking=False):return self.reply({'error':'다른 차트를 계산 중입니다.','code':'COMPUTE_BUSY'},429,retry_after=3)
                    try:
                        if not self.server.limits.allow(('presentation',user['id']),1,60):return self.reply({'error':'새 발표 시연은 1분에 한 번 실행할 수 있어요.'},429)
                        result=presentation.prepare(app,data.get('id'),data.get('symbol'),data.get('limit',20),draft=data.get('draft'))
                    finally:self.server.replay_slot.release()
                    self.server.accounts.save_setting('presentation-'+str(user['id']),result)
                    return self.reply(result)
                if action=='signal':return self.reply(presentation.send(self.server.accounts,self.server.push,user,data.get('run'),data.get('events')))
                if action=='report':return self.reply(presentation.report(self.server.accounts,self.server.push,user['id'],data.get('run')))
                raise ValueError('시연 실행 방식을 선택하세요.')
            elif self.path == '/api/paper/start':
                if app.demo or not isinstance(self.server.market, SharedMarket):
                    raise ValueError('실제 시세 캐시가 연결된 앱에서 가상 투자를 시작할 수 있습니다.')
                return self.reply(app.paper.start(data))
            elif self.path == '/api/paper/update':
                return self.reply(app.paper.update(data))
            elif self.path == '/api/paper/delete':
                events=app.paper.delete(data.get('id'))
                self.server.push.cancel_paper_events(user['id'],events)
            elif self.path == '/api/paper/restore':
                app.paper.restore(data.get('id'))
            elif self.path == '/api/paper/stop':
                app.paper.stop(data.get('id'))
            elif self.path == '/api/paper/templates/delete':
                app.paper.delete_template(data.get('id'))
            elif self.path == '/api/paper/templates/restore':
                app.paper.restore_template(data.get('id'))
            elif self.path == '/api/paper/templates':
                return self.reply(app.paper.save_template(data))
            elif self.path == '/api/paper/simulate-rule':
                if app.demo or not isinstance(self.server.market, SharedMarket):
                    raise ValueError('실제 시세 캐시가 연결된 앱에서 시작할 수 있어요.')
                return self.reply(app.paper.simulate_rule(data))
            elif self.path == '/api/rules/cancel-batch':
                app.cancel_rule_batch(data)
            elif self.path == '/api/paper/state':
                result=app.paper.state(data.get('id'),data.get('before'))
                self.server.attach_paper_live(result)
                result['push']=self.server.push.alert_states(user['id'],[PUSH_BASE+e['id'] for e in result.get('events',[])])
                return self.reply(result)
            elif self.path == '/api/rules/rearm':
                return self.reply(dict(id=app.rearm_rule(data.get('id'))))
            elif self.path == '/api/rule-preview':
                if self.server.public_origin and data.get('source') != 'market':
                    raise ValueError('배포 앱은 저장된 실제 일봉으로만 미리 보기를 제공합니다.')
                return self.reply(app.preview_rule(data))
            elif self.path == '/api/indicator-state':
                return self.reply(app.indicator_data(data['symbol']))
            elif self.path == '/api/indicator-preview':
                return self.reply(app.preview_indicators(data))
            elif self.path == '/api/validations':
                return self.reply(app.validation_history(data.get('before')))
            elif self.path == '/api/validations/detail':
                return self.reply(app.validation_detail(data.get('id')))
            elif self.path == '/api/cancel':
                with closing(app.db()) as db, db:
                    db.execute('UPDATE rules SET enabled=0 WHERE id=?', (int(data['id']),))
            elif self.path == '/api/test-quote':
                if not app.demo:
                    raise ValueError('테스트 시세는 테스트 모드에서만 사용할 수 있습니다.')
                symbol = data['symbol']
                with closing(app.db()) as db:
                    if not db.execute('SELECT 1 FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone():
                        raise ValueError('등록 종목을 선택하세요.')
                app.evaluate(symbol, dict(price=number(data['price'], '테스트 가격'), timestamp=time.time()))
            elif self.path == '/api/check':
                result = self.server.market.view(row['symbol'] for row in app.state()['holdings'])['last_check'] \
                    if isinstance(self.server.market, SharedMarket) else None
                result = result or dict(timestamp=0, checked=0, failures=[], errors={}, skipped=[])
                return self.reply(result)
            elif self.path == '/api/push/subscribe':
                self.server.push.register(user['id'], self.token(), data)
            elif self.path == '/api/push/sync':
                self.server.push.register(user['id'], self.token(), data, automatic=True)
            elif self.path == '/api/push/unsubscribe':
                self.server.push.remove(user['id'], data['endpoint'])
            elif self.path == '/api/push/test':
                if not self.server.push.state(user['id'], self.token())['subscribed']:
                    raise ValueError('이 기기에서 먼저 푸시 알림을 켜주세요.')
                if not self.server.limits.allow(('push-test', user['id']), 1, 60):
                    return self.reply({'error': '테스트 알림은 1분에 한 번 보낼 수 있습니다.'}, 429)
                if data.get('scenario')=='rule-flow':
                    report=verify_rule_flow(App);queued=0;report['alert_ids']=[]
                    for check in report['checks']:
                        side='매수' if check['side']=='buy' else '매도'
                        alert_id=-time.time_ns();report['alert_ids'].append(alert_id)
                        queued+=self.server.push.queue(user,alert_id,time.time(),'[테스트 종목] '+side+' 조건이 충족되었어요',
                            'TEST-KR · 가상 시세 '+str(check['price'])+' · RSI '+str(check['rsi'])+'\n단방향 룰 판단 → 기록 → 중복 방지 검증 완료\n실제 종목·시세·매매 기록과 무관한 테스트입니다.',kind='test',url='/#alerts')
                    report['queued']=queued
                    self.server.accounts.save_setting('rule-diagnostic-'+str(user['id']),report)
                    return self.reply(report)
                self.server.push.queue(user, -time.time_ns(), time.time(), 'Fintech Sandbox 연결 확인',
                                       '휴대폰 수신 확인용 테스트입니다.\n요청 시각 '+korea_time(time.time()),
                                       session_digest=sha256(self.token().encode()).digest(),kind='test')
            elif self.path == '/api/push/quiet':
                return self.reply(dict(quiet={k: v for k, v in self.server.push.quiet(user['id'], data).items() if k not in ('start_min', 'end_min')}))
            elif self.path == '/api/push/confirm-test':
                self.server.push.confirm_test(user['id'],self.token(),int(data['id']))
            else:
                return self.reply({'error': '페이지가 없습니다.'}, 404)
            self.reply({'ok': True})
        except PortfolioBusy:
            self.reply({'error':'내 투자 정보를 준비 중입니다. 잠시 기다려 주세요.','code':'PORTFOLIO_BUSY'},503,retry_after=3)
        except ValueError as error:
            self.reply({'error': str(error)}, 400)
        except (KeyError, TypeError, AttributeError, OverflowError):
            self.reply({'error': '입력값을 확인하세요.'}, 400)
        except DATABASE_ERRORS + (OSError, subprocess.TimeoutExpired):
            self.reply({'error': '처리를 완료하지 못했습니다. 다시 시도하세요.'}, 503)


class SandboxServer(ThreadingHTTPServer):
    # Python 3.13's small default accept backlog loses classroom-sized bursts.
    # Active request threads and password verification remain separately bounded.
    request_queue_size=64
    daemon_threads = True

    def __init__(self, port, directory):
        provider = os.getenv('MARKET_PROVIDER', 'yahoo')
        if provider not in ('yahoo', 'kis', 'test'):
            raise ValueError('MARKET_PROVIDER는 yahoo, kis 또는 test여야 합니다.')
        self.market = YahooClient() if provider == 'yahoo' else KisClient.from_env() if provider == 'kis' else None
        if provider == 'kis' and self.market is None:
            raise ValueError('KIS 키를 설정하세요.')
        self.public_origin = (os.getenv('SANDBOX_PUBLIC_ORIGIN') or os.getenv('RENDER_EXTERNAL_URL', '')).rstrip('/')
        if os.getenv('SANDBOX_HOSTED') == '1' and not self.public_origin:
            raise ValueError('SANDBOX_PUBLIC_ORIGIN에 공개 HTTPS 주소를 설정하세요.')
        origin = urlsplit(self.public_origin)
        if self.public_origin and (origin.scheme != 'https' or not origin.hostname or origin.username
                or origin.password or origin.path or origin.query or origin.fragment
                or self.market is None):
            raise ValueError('Hosted mode requires an HTTPS URL and a market provider.')
        database_url = os.getenv('DATABASE_URL', '').strip()
        if os.getenv('SANDBOX_REQUIRE_DATABASE') == '1' and not database_url:
            raise ValueError('DATABASE_URL에 PostgreSQL 연결을 설정하세요. 로컬 파일 저장으로 대체하지 않습니다.')
        self.accounts = Accounts(directory, database_url)
        self.vision = CaptureAI(self.accounts)
        if self.market is not None:
            self.market = SharedMarket(self.accounts, self.market)
        self.research=Research(self.accounts,self.market,enabled=provider!='test')
        self.push = Push(self.accounts, auto_subject=self.public_origin
                         if os.getenv('SANDBOX_AUTO_PUSH') == '1' else '')
        self.research_signals=ResearchSignals(self.research,self.push)
        self.auth_slots = threading.BoundedSemaphore(2)
        self.replay_slot = threading.BoundedSemaphore(1)
        self.connections = threading.BoundedSemaphore(32)
        self.limits = RateLimiter()
        self.portfolios = {}
        self.portfolio_initializing=set()
        self.portfolio_init_slot=threading.BoundedSemaphore(1)
        self.next_daily_reconcile = 0
        self.next_weekly_scan = 0
        self.portfolio_lock = threading.Lock()
        self.workers = []
        # Apply the owner-requested removal to every existing account at startup,
        # including accounts that do not log in or have no active alerts.
        for user_id in self.accounts.user_ids():
            self.portfolio(user_id)
        self.sheets = SheetsSync(self.accounts, self.portfolio)
        bind = os.getenv('SANDBOX_BIND_HOST', '0.0.0.0' if self.public_origin else '127.0.0.1')
        if bind not in ('127.0.0.1', '0.0.0.0'):
            raise ValueError('SANDBOX_BIND_HOST must be a local bind address.')
        super().__init__((bind, port), Handler)

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()

    def portfolio(self, user_id):
        with self.portfolio_lock:
            if user_id in self.portfolios:return self.portfolios[user_id]
            if user_id in self.portfolio_initializing or not self.portfolio_init_slot.acquire(blocking=False):raise PortfolioBusy()
            self.portfolio_initializing.add(user_id)
        try:
            path=self.accounts.directory/f'portfolio-{user_id}.sqlite3'
            database=Database(path,f'fintech_user_{int(user_id)}',self.accounts.database.url)
            app=App(path,allow_mail=False,market=self.market,database=database)
            app.clear_holding_financials()
            with self.portfolio_lock:self.portfolios[user_id]=app
            return app
        finally:
            with self.portfolio_lock:self.portfolio_initializing.discard(user_id)
            self.portfolio_init_slot.release()

    def attach_paper_live(self, paper_state):
        if not isinstance(self.market, SharedMarket) or not paper_state:
            return
        strategy = paper_state.get('strategy')
        positions = paper_state.get('positions')
        if not strategy or not positions:
            return
        config = strategy.get('config') or {}
        quotes = {q['symbol']: q for q in self.market.view(p['symbol'] for p in positions)['quotes']}
        simulate = bool(config.get('simulate'))
        ref_average = None
        if not simulate and config.get('reference_average'):
            try:
                ref_average = Decimal(str(config['reference_average']))
            except (InvalidOperation, ValueError, TypeError):
                ref_average = None
        for p in positions:
            sym = p['symbol']
            avg = ref_average
            if simulate:
                try:
                    qty = Decimal(str(p.get('quantity', '0')))
                    cost = Decimal(str(p.get('cost', '0')))
                    avg = (cost / qty) if qty > 0 else None
                except (InvalidOperation, ValueError, TypeError):
                    avg = None
            p['live'] = signals.live_comparison(
                config,
                self.market.public_daily_history(sym),
                snapshot=self.market.public_snapshot(sym),
                quote=quotes.get(sym),
                average=avg,
                currency=BY_SYMBOL.get(sym, {}).get('currency', 'USD'),
            )

    def queue_alerts(self, user):
        if not self.push.enabled:
            return
        for alert in self.portfolio(user['id']).state()['alerts']:
            if alert['mode'] != 'market':
                continue
            body = alert_message(alert,STOCKS[alert['symbol']],TYPES[alert['kind']])
            self.push.queue(user, alert['id'], alert['created'], '내 투자 조건 충족을 확인했어요', body)
        for event in self.portfolio(user['id']).paper.notifications():
            details=json.loads(event['details'])
            side='매수' if event['kind'].endswith('buy') else '매도'
            title='[가상 투자] '+side+(' 신호' if event['kind'].startswith('signal') else ' 가상 매매')
            config=json.loads(event['strategy_config'])
            if config['model']=='trade_rule' and config.get('simulate'):
                continue  # The owned source rule sends the condition alert; simulation records stay in-app.
            signals_only = config['model'] in ('signals','trade_rule') and not config.get('simulate')
            if signals_only:
                title=(side+' 조건이 충족되었어요') if config['model']=='trade_rule' else '상승 신호를 확인했어요' if event['kind']=='signal_buy' else '하락 신호를 확인했어요'
            strategy_name=config.get('name') or '투자 규칙 #'+str(event['strategy_id'])
            body=strategy_name+' · '+STOCKS[event['symbol']]+' · 기준 시각 '+korea_time(event['observed'])
            body+='\n'+(details.get('summary','내가 설정한 신호 조건을 새로 충족했어요.') if signals_only else
                         '다음에 확인한 가격으로 가상 매매를 기록해요.' if event['kind'].startswith('signal') else '가상 매매 가격 '+details['execution_price'])
            body+='\n실제 주문은 실행하지 않았습니다.'
            self.push.queue(user,PUSH_BASE+event['id'],event['created'],title,body,kind='paper',url='/#strategy/'+str(event['strategy_id']))

    def queue_weekly_reports(self, now=None):
        now = time.time() if now is None else now
        if now < self.next_weekly_scan or not self.push.enabled:
            return
        self.next_weekly_scan = now+600
        with closing(self.accounts.connect()) as db:
            sessions = [dict(row) for row in db.execute(
                'SELECT DISTINCT users.id,users.username,sessions.digest,sessions.expires '
                'FROM users JOIN sessions ON users.id=sessions.user_id '
                'JOIN push_subscriptions ON push_subscriptions.session_digest=sessions.digest '
                'WHERE sessions.expires>? AND sessions.expires<=?',(now,now+86400))]
        for session in sessions:
            report = self.portfolio(session['id']).weekly_report(now)
            body = (f"최근 7일 · 새 규칙 {report['new_rules']}개 / 조건 충족 {report['alerts']}건\n"
                    f"등록 종목 {report['holdings']}개 · 감시 중 {report['active_rules']}개\n"
                    f"로그인 만료 {korea_time(session['expires'])}\n앱을 열어 로그인 상태를 유지해 주세요.")
            body += '\n만료 전에 앱에 접속하면 로그인 기간이 자동으로 7일 연장됩니다.'
            queued = self.push.queue(session,WEEKLY_ID_BASE+int(session['expires']),now,'로그인 만료 전 접속해 주세요',body,
                                     session_digest=session['digest'],expires=session['expires'],kind='weekly')
            if queued:
                self.accounts.save_setting(f"weekly-report-{session['id']}",report)

    def apply_market_quote(self, symbol, quote):
        with closing(self.accounts.connect()) as db:
            users = [dict(row) for row in db.execute('SELECT id,username FROM users')]
        for user in users:
            # A first-time account has no ready portfolio yet. Its initialization
            # must not interrupt delivery/evaluation for established accounts.
            try:app = self.portfolio(user['id'])
            except PortfolioBusy:continue
            with closing(app.db()) as db:
                holding = db.execute('SELECT 1 FROM holdings WHERE symbol=? AND archived=0', (symbol,)).fetchone()
            if holding:
                if quote.get('event') == 'daily':
                    app.evaluate_indicators(symbol, quote['snapshot'])
                    if symbol in app.paper.symbols():
                        app.paper.daily(symbol,quote['snapshot'],self.market.daily_history(symbol))
                else:
                    app.evaluate(symbol, quote)
                    app.paper.quote(symbol,quote)
                self.queue_alerts(user)

    def reconcile_daily(self, now=None):
        """Replay cached observations and committed alerts after interrupted work."""
        now = time.time() if now is None else now
        if now < self.next_daily_reconcile or not isinstance(self.market, SharedMarket):
            return
        self.next_daily_reconcile = now + 60
        snapshots = {}
        with closing(self.accounts.connect()) as db:
            users = [dict(row) for row in db.execute('SELECT id,username FROM users')]
        for user in users:
            try:
                self.reconcile_user(user, snapshots)
            except Exception as error:
                print(f'계정 감시 기록 복구 재시도 필요 [{type(error).__name__}]', flush=True)

    def reconcile_user(self, user, snapshots):
        app = self.portfolio(user['id'])
        app.paper.expire_pending()
        with closing(app.db()) as db:
            rules = db.execute("SELECT DISTINCT symbol,kind FROM rules WHERE enabled=1 AND mode='market'").fetchall()
        for symbol in {row['symbol'] for row in rules if row['kind'] == 'indicators'}:
            if symbol not in snapshots:
                snapshots[symbol] = self.market.indicator_snapshot(symbol)['snapshot']
            if snapshots[symbol]:
                app.evaluate_indicators(symbol, snapshots[symbol])
        for symbol in {row['symbol'] for row in rules if row['kind'] != 'indicators'}:
            try:
                app.evaluate(symbol, self.market.quote(symbol))
            except ValueError:
                continue  # First quote may not have arrived yet.
        for symbol in app.paper.symbols():
            if symbol not in snapshots:
                snapshots[symbol]=self.market.indicator_snapshot(symbol)['snapshot']
            if snapshots[symbol]:
                app.paper.daily(symbol,snapshots[symbol],self.market.daily_history(symbol))
            try:
                app.paper.quote(symbol,self.market.quote(symbol))
            except ValueError:
                pass
        # Includes fulfilled rules: a crash can occur between alert commit and enqueue.
        self.queue_alerts(user)

    def start_workers(self):
        def monitor():
            updated = self.market.step()
            if updated:
                self.apply_market_quote(*updated)
        self.workers = [Worker('market', monitor, 1),
                        Worker('reconcile', self.reconcile_daily, 5),
                        Worker('reports', self.queue_weekly_reports, 30),
                        Worker('push', self.push.deliver, 5)]
        for worker in self.workers:
            worker.thread.start()
        # A reporting outage must never fail the market/push health check or
        # restart the serving container. It has its own retrying worker.
        if self.sheets.enabled:
            self.sheets_worker = Worker('sheets', self.sheets.cycle, 30)
            self.sheets_worker.thread.start()
        # Optional external research outages never interrupt price/rule/push work.
        self.research_worker=Worker('research',self.research.step,5)
        self.research_worker.thread.start()
        self.research_signal_worker=Worker('research_signals',self.research_signals.step,5)
        self.research_signal_worker.thread.start()
        self.research_outcome_worker=Worker('research_outcomes',self.research_signals.forward.step,5)
        self.research_outcome_worker.thread.start()


def create_server(port,directory):
    # A new pod can overlap a busy old pod/DB during rollout. Initialization is
    # idempotent, and workers only start after the whole constructor succeeds.
    for attempt in range(1,4):
        try:
            return SandboxServer(port,directory)
        except DATABASE_ERRORS + (OSError,) as error:
            code,hint=failure_hint(error)
            transient=code in {'DB_TIMEOUT','DB_STARTING','DB_CONNECTION_LIMIT','DB_NETWORK'} or getattr(error,'sqlstate',None) in {'55P03','40P01','40001'}
            if not transient or attempt==3:
                raise SystemExit(f'데이터 저장소 초기화 실패 [{code}]: {hint}') from None
            delay=2**attempt
            print(f'Database startup retry [{code}] attempt {attempt}/3 in {delay}s',flush=True)
            time.sleep(delay)


if __name__ == '__main__':
    server=create_server(int(os.getenv('PORT') or os.getenv('SANDBOX_PORT', '8771')),
                         os.getenv('SANDBOX_DATA_DIR', str(ROOT/'data')))

    if server.market:
        server.start_workers()
    print(f'Fintech Sandbox: http://127.0.0.1:{server.server_port}/', flush=True)
    server.serve_forever()
