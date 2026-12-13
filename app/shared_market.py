"""One persistent quote/history cache, filled only by the background worker."""
from contextlib import closing
from datetime import datetime, time as day_time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from math import isfinite
import time
import json
from zoneinfo import ZoneInfo
import threading

from catalog import CATALOG, BY_SYMBOL, supported_symbol
from indicators import calculate_series
from market_schedule import schedule, display_schedule, next_settlement
from rule_status import rule_status

INTERVAL = 600
REQUEST_GAP = 10


def session_times(symbol, now):
    korean = BY_SYMBOL[symbol]['region'] == 'KR'
    zone = ZoneInfo('Asia/Seoul' if korean else 'America/New_York')
    local = datetime.fromtimestamp(now, zone)
    opening = day_time(9, 0) if korean else day_time(9, 30)
    closing_time = day_time(15, 30) if korean else day_time(16, 0)
    return local, opening, closing_time


def session_open(symbol, now):
    return schedule(symbol, now)['state'] == 'open'


def next_quote_time(symbol, now):
    info = schedule(symbol, now)
    # Stagger each region's opening requests; never burst all tickers together.
    region_rows = [row for row in CATALOG if row['region'] == BY_SYMBOL[symbol]['region']]
    offset = next(index for index, row in enumerate(region_rows) if row['symbol'] == symbol) * REQUEST_GAP
    if info['state'] == 'open' and now + INTERVAL < info['closes_at']:
        return now + INTERVAL
    # One final refresh after delayed closing bars have settled, including early closes.
    last_close = info['closes_at'] if info['closes_at'] and now >= info['closes_at'] else info['previous_close_at']
    final_refresh = last_close + 45 * 60 + offset
    if info['closes_at'] and info['state'] == 'open':
        return info['closes_at'] + 45 * 60 + offset
    if now < final_refresh:
        return final_refresh
    return info['next_open_at'] + offset


def next_history_time(symbol, now):
    return next_settlement(symbol, now)


def quote_eligible(symbol, observed, received, permitted, now, market=None):
    if not all(isfinite(value) for value in (observed, received)) or not 0 < observed <= received <= now + 60:
        return False
    if now-observed > 5400 or now-received > 1800:
        return False
    info = market if market is not None else schedule(symbol, now)
    if info['state'] == 'open':
        return bool(permitted and info['opens_at'] <= observed <= now and now-observed <= 1800)
    # Delayed bars near today's close may be received after trading stops.
    # Accept only the settled, same-session tail; never yesterday's bar or a holiday quote.
    closing = info['closes_at']
    return bool(info['state'] == 'closed' and closing and closing+1800 <= received <= now <= closing+3600
                and closing-1800 <= observed < closing and now-received <= 1800)


class SharedMarket:
    def __init__(self, accounts, provider, now=None):
        self.database = accounts.database
        self.provider = provider
        self.name, self.source = provider.name, provider.source
        self.next_attempt = 0
        self._cache_lock=threading.RLock()
        self._public_cache=None
        self._bars_cache={}
        now = time.time() if now is None else now
        with closing(self.database.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS market_symbols (
                    symbol TEXT PRIMARY KEY, name TEXT NOT NULL, region TEXT NOT NULL,
                    ticker TEXT NOT NULL, price TEXT, timestamp REAL NOT NULL DEFAULT 0,
                    received_at REAL NOT NULL DEFAULT 0, eligible INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '', history_error TEXT NOT NULL DEFAULT '',
                    next_quote REAL NOT NULL, next_history REAL NOT NULL,
                    lease_until REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS market_bars (
                    symbol TEXT NOT NULL REFERENCES market_symbols(symbol),
                    day TEXT NOT NULL, price TEXT NOT NULL, PRIMARY KEY(symbol,day)
                );
                CREATE TABLE IF NOT EXISTS market_clock (
                    name TEXT PRIMARY KEY, next_request REAL NOT NULL DEFAULT 0
                );
            ''')
            for table, fields in {
                'market_bars': [('high', 'TEXT'), ('volume', 'TEXT'), ('low', 'TEXT'), ('adjusted_close', 'TEXT')],
                'market_symbols': [('indicator_snapshot', "TEXT NOT NULL DEFAULT ''"),
                                   ('history_version', 'INTEGER NOT NULL DEFAULT 0')]
            }.items():
                columns = db.columns(table)
                for name, definition in fields:
                    if name not in columns:
                        db.execute('ALTER TABLE ' + table + ' ADD COLUMN ' + name + ' ' + definition)
            regions=[[row for row in CATALOG if row['region']==region] for region in ('KR','US')]
            staggered = [item for pair in zip(*regions) for item in pair]
            for index, row in enumerate(staggered):
                db.execute('INSERT INTO market_symbols(symbol,name,region,ticker,next_quote,next_history) '
                           'VALUES(?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET '
                           'name=excluded.name,region=excluded.region,ticker=excluded.ticker',
                           (row['symbol'], row['name'], row['region'], row['ticker'],
                            now + index * REQUEST_GAP, now + 300 + index * REQUEST_GAP))
                due = now + index * REQUEST_GAP
                db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=? AND history_version<2 AND next_history>?',
                           (due, row['symbol'], due))
            db.execute("INSERT INTO market_clock(name,next_request) VALUES('upstream',0) ON CONFLICT(name) DO NOTHING")
            previous=db.execute("SELECT next_request FROM market_clock WHERE name='quote-interval'").fetchone()
            if not previous or previous[0]>INTERVAL:
                # Bring old one-hour schedules forward once, only for markets
                # currently open. Keep the shared request gap and closed sessions.
                for rows in regions:
                    if not session_open(rows[0]['symbol'],now):continue
                    for index,stock in enumerate(rows):
                        cached=db.execute('SELECT received_at,next_quote FROM market_symbols WHERE symbol=? AND price IS NOT NULL',(stock['symbol'],)).fetchone()
                        if cached:
                            due=max(cached['received_at']+INTERVAL,now+index*REQUEST_GAP)
                            if due<cached['next_quote']:db.execute('UPDATE market_symbols SET next_quote=? WHERE symbol=?',(due,stock['symbol']))
            db.execute("INSERT INTO market_clock(name,next_request) VALUES('quote-interval',?) ON CONFLICT(name) DO UPDATE SET next_request=excluded.next_request",(INTERVAL,))

    def _claim(self, now):
        with closing(self.database.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            clock = db.execute("SELECT next_request FROM market_clock WHERE name='upstream'").fetchone()
            if clock['next_request'] > now:
                return None
            row = db.execute('SELECT * FROM market_symbols WHERE lease_until<=? '
                             'AND (next_quote<=? OR next_history<=?) '
                             'ORDER BY CASE WHEN price IS NULL AND next_quote<=? THEN 0 '
                             'WHEN next_quote<=? THEN 1 ELSE 2 END, '
                             'CASE WHEN next_quote<=? THEN next_quote ELSE next_history END,symbol LIMIT 1',
                             (now, now, now, now, now, now)).fetchone()
            if not row:
                return None
            db.execute('UPDATE market_symbols SET lease_until=? WHERE symbol=?', (now + 120, row['symbol']))
            db.execute("UPDATE market_clock SET next_request=? WHERE name='upstream'", (now + REQUEST_GAP,))
            return row['symbol'], 'quote' if row['next_quote'] <= now else 'history'

    def step(self, now=None):
        now = time.time() if now is None else now
        if now < self.next_attempt:
            return None
        self.next_attempt = now + REQUEST_GAP
        job = self._claim(now)
        if not job:
            return None
        symbol, operation = job
        try:
            if operation == 'quote':
                quote = self.provider.quote(symbol)
                price = Decimal(str(quote['price']))
                if not price.is_finite() or price <= 0 or not 0 < quote['timestamp'] <= now + 60:
                    raise ValueError('시세 응답을 확인하지 못했습니다.')
                with closing(self.database.connect()) as db, db:
                    db.execute('UPDATE market_symbols SET price=?,timestamp=?,received_at=?,eligible=?,error=?,next_quote=?,lease_until=0 '
                               'WHERE symbol=? AND timestamp<=?',
                               (str(price), quote['timestamp'], quote.get('received_at', now),
                                int(quote_eligible(symbol, quote['timestamp'], quote.get('received_at', now), quote.get('eligible', True), now)), '',
                                next_quote_time(symbol, now), symbol, quote['timestamp']))
                    # An older provider response must not overwrite newer data,
                    # but must release its lease and respect the next interval.
                    db.execute('UPDATE market_symbols SET lease_until=0,next_quote=? WHERE symbol=?',
                               (next_quote_time(symbol, now), symbol))
                self._invalidate_cache(symbol)
                return symbol, self.quote(symbol, now=now)
            rich = callable(getattr(type(self.provider), 'daily_bars', None))
            with closing(self.database.connect()) as db:
                previous = db.execute('SELECT history_error FROM market_symbols WHERE symbol=?',(symbol,)).fetchone()
            repairing = rich and bool(previous['history_error']) and callable(getattr(type(self.provider),'repair_daily_bars',None))
            bars = (self.provider.repair_daily_bars(symbol) if repairing else self.provider.daily_bars(symbol)) if rich else [dict(day=day, price=price) for day, price in self.provider.history(symbol)]
            if not bars:
                raise ValueError('완료된 일봉이 없습니다.')
            validated = []
            for bar in bars:
                day, price = bar['day'], bar['price']
                date = datetime.strptime(day, '%Y-%m-%d').date()
                local, _, close = session_times(symbol, now)
                observed = float(bar.get('as_of', datetime.combine(date, close, local.tzinfo).timestamp()))
                if (not isfinite(observed) or observed <= 0 or observed + 1800 > now
                        or datetime.fromtimestamp(observed, local.tzinfo).date() != date):
                    raise ValueError('일봉 날짜를 확인하지 못했습니다.')
                value = Decimal(str(price))
                if not value.is_finite() or value <= 0:
                    raise ValueError('일봉 응답을 확인하지 못했습니다.')
                high = Decimal(str(bar['high'])) if bar.get('high') is not None else None
                low = Decimal(str(bar['low'])) if bar.get('low') is not None else None
                volume = Decimal(str(bar['volume'])) if bar.get('volume') is not None else None
                adjusted = Decimal(str(bar['adjusted_close'])) if bar.get('adjusted_close') is not None else None
                if adjusted is not None and (not adjusted.is_finite() or adjusted <= 0):
                    raise ValueError('수정 종가 응답을 확인하지 못했습니다.')
                if high is not None and (not high.is_finite() or high < value):
                    raise ValueError('고가 응답을 확인하지 못했습니다.')
                if low is not None and (not low.is_finite() or low <= 0 or low > value):
                    raise ValueError('저가 응답을 확인하지 못했습니다.')
                if volume is not None and (not volume.is_finite() or volume < 0):
                    raise ValueError('거래량 응답을 확인하지 못했습니다.')
                validated.append((symbol, day, str(value), str(high) if high is not None else None,
                                  str(volume) if volume is not None else None, str(low) if low is not None else None,
                                  str(adjusted) if adjusted is not None else None))
            if [row[1] for row in validated] != sorted(set(row[1] for row in validated)):
                raise ValueError('일봉 순서를 확인하지 못했습니다.')
            with closing(self.database.connect()) as db, db:
                db.executemany('INSERT INTO market_bars(symbol,day,price,high,volume,low,adjusted_close) VALUES(?,?,?,?,?,?,?) '
                               'ON CONFLICT(symbol,day) DO UPDATE SET '
                               'adjusted_close=excluded.adjusted_close,'
                               'high=CASE WHEN excluded.high IS NOT NULL THEN excluded.high WHEN CAST(market_bars.price AS NUMERIC)=CAST(excluded.price AS NUMERIC) THEN market_bars.high ELSE NULL END,'
                               'low=CASE WHEN excluded.low IS NOT NULL THEN excluded.low WHEN CAST(market_bars.price AS NUMERIC)=CAST(excluded.price AS NUMERIC) THEN market_bars.low ELSE NULL END,'
                               'volume=CASE WHEN excluded.volume IS NOT NULL THEN excluded.volume WHEN CAST(market_bars.price AS NUMERIC)=CAST(excluded.price AS NUMERIC) THEN market_bars.volume ELSE NULL END,'
                               'price=excluded.price', validated)
                merged=[dict(row) for row in db.execute('SELECT day,price,high,volume FROM market_bars WHERE symbol=? AND day>=? AND day<=? ORDER BY day',
                                                       (symbol,validated[0][1],validated[-1][1]))]
                series=calculate_series(merged)
                snapshot=dict(series[-1],received_at=now,as_of=observed,source=self.source)
                missing=[key for key in ('rsi','volume','drawdown','ma_distance') if snapshot.get(key) is None] if rich else []
                partial=bool(missing)
                labels={'rsi':'주가 온도계','volume':'거래량','drawdown':'52주 최고가 대비 하락폭','ma_distance':'평균가 대비 위치'}
                error=(' · '.join(labels[key] for key in missing)+' 데이터 보류 · 재조회 중이며 사용 가능한 지표는 유지합니다.') if partial else ''
                version = 2 if all(row[5] is not None for row in validated) else 1
                db.execute('UPDATE market_symbols SET history_error=?,next_history=?,lease_until=0,indicator_snapshot=?,history_version=? WHERE symbol=?',
                           (error, now + (3600 if repairing else 300) if partial else next_history_time(symbol, now), json.dumps(snapshot, allow_nan=False), version, symbol))
            self._invalidate_cache(symbol)
            return symbol, dict(event='daily', snapshot=snapshot)
        except (OSError, ValueError, InvalidOperation, KeyError, TypeError):
            # Fixed errors only: provider exceptions must not become public logs.
            with closing(self.database.connect()) as db, db:
                if operation == 'quote':
                    db.execute('UPDATE market_symbols SET error=?,next_quote=?,lease_until=0 WHERE symbol=?',
                               ('시세 조회를 재시도하고 있습니다.', now + 60, symbol))
                else:
                    db.execute('UPDATE market_symbols SET history_error=?,next_history=?,lease_until=0 WHERE symbol=?',
                               ('과거 일봉 조회를 재시도하고 있습니다.', now + 300, symbol))
            self._invalidate_cache(symbol)
            return None

    def quote(self, symbol, now=None):
        symbol = supported_symbol(symbol)
        now = time.time() if now is None else now
        with closing(self.database.connect()) as db:
            row = db.execute('SELECT * FROM market_symbols WHERE symbol=?', (symbol,)).fetchone()
        if not row or row['price'] is None:
            raise ValueError('서버가 이 종목의 첫 시세를 준비 중입니다. 잠시 후 다시 확인해 주세요.')
        return dict(price=row['price'], timestamp=row['timestamp'], received_at=row['received_at'],
                    eligible=bool(not row['error'] and quote_eligible(symbol, row['timestamp'], row['received_at'], row['eligible'], now)),
                    currency=BY_SYMBOL[symbol]['currency'], source=self.source)

    def history(self, symbol):
        symbol = supported_symbol(symbol)
        cutoff = (session_times(symbol, time.time())[0].date() - timedelta(days=90)).isoformat()
        with closing(self.database.connect()) as db:
            rows = db.execute('SELECT day,price FROM market_bars WHERE symbol=? AND day>=? ORDER BY day DESC', (symbol, cutoff)).fetchall()
        if not rows:
            raise ValueError('서버가 과거 일봉을 준비 중입니다. 잠시 후 다시 확인해 주세요.')
        return tuple((row['day'], row['price']) for row in reversed(rows))

    def indicator_snapshot(self, symbol):
        symbol = supported_symbol(symbol)
        with closing(self.database.connect()) as db:
            row = db.execute('SELECT indicator_snapshot,history_error FROM market_symbols WHERE symbol=?', (symbol,)).fetchone()
        snapshot = json.loads(row['indicator_snapshot']) if row and row['indicator_snapshot'] else None
        return dict(snapshot=snapshot, error=row['history_error'] if row else '', provider=self.name)

    def daily_history(self, symbol):
        symbol = supported_symbol(symbol)
        with closing(self.database.connect()) as db:
            rows=db.execute('SELECT day,price,high,low,volume,adjusted_close FROM market_bars WHERE symbol=? ORDER BY day',(symbol,)).fetchall()
        return [dict(row) for row in rows]

    def public_daily_history(self, symbol):
        symbol = supported_symbol(symbol)
        with self._cache_lock:
            cached = self._bars_cache.get(symbol)
            if cached and cached[0] > time.monotonic():
                return cached[1]
        rows = tuple(self.daily_history(symbol)[-750:])
        with self._cache_lock:
            self._bars_cache[symbol] = (time.monotonic() + 1, rows)
        return rows

    def public_snapshot(self, symbol):
        symbol = supported_symbol(symbol)
        for row in self._public_rows():
            if row['symbol'] == symbol:
                try:
                    snap = json.loads(row['indicator_snapshot']) if row.get('indicator_snapshot') else None
                    return snap if isinstance(snap, dict) else None
                except (ValueError, TypeError):
                    return None
        return None

    def _invalidate_cache(self,symbol=None):
        with self._cache_lock:
            self._public_cache=None
            if symbol is None:
                self._bars_cache.clear()
            else:
                self._bars_cache.pop(symbol, None)

    def _public_rows(self):
        # UI-only public market data. Actual alert/trade evaluation continues to
        # use fresh quote()/indicator_snapshot() reads, never this display cache.
        with self._cache_lock:
            now=time.time()
            if not self._public_cache or self._public_cache[0]<=time.monotonic() or not 0<=now-self._public_cache[1]<1:
                with closing(self.database.connect()) as db:rows=db.execute('SELECT * FROM market_symbols').fetchall()
                self._public_cache=(time.monotonic()+1,now,tuple(dict(row) for row in rows))
            return [dict(row) for row in self._public_cache[2]]

    def rule_states(self, rules, alerts, workers):
        rows={r['symbol']:r for r in self._public_rows()}
        quotes={r['symbol']:r for r in self.view({r['symbol'] for r in rules})['quotes']}
        fulfilled={r['rule_id'] for r in alerts}
        return {str(r['id']):rule_status(r,dict(rows.get(r['symbol'],{}),quote=quotes.get(r['symbol'],{})),
                                       workers,bool(r.get('fulfilled')) or r['id'] in fulfilled) for r in rules}

    def catalog(self):
        keys=('symbol','price','timestamp','received_at','error','history_error','indicator_snapshot')
        rows={row['symbol']:{key:row[key] for key in keys} for row in self._public_rows()}
        for row in rows.values():
            snapshot = json.loads(row.pop('indicator_snapshot')) if row['indicator_snapshot'] else None
            row.pop('indicator_snapshot', None)
            row['indicators_ready'] = bool(snapshot and all(snapshot.get(key) is not None for key in ('rsi','volume','drawdown','ma_distance')))
            row['indicator_day'] = snapshot['day'] if snapshot else None
        return [dict(stock, **{key: value for key, value in rows.get(stock['symbol'], {}).items() if key != 'symbol'})
                for stock in CATALOG]

    def view(self, symbols):
        selected = set(symbols) & BY_SYMBOL.keys()
        now = time.time()
        rows=[row for row in self._public_rows() if row['symbol'] in selected]
        quotes, failures, errors, skipped = [], [], {}, []
        for row in rows:
            symbol = row['symbol']
            if row['error'] or row['price'] is None:
                failures.append(symbol)
                errors[symbol] = row['error'] or '첫 시세를 준비 중입니다.'
            market = display_schedule(symbol, now)
            eligible = bool(market['state']!='preparing' and not row['error'] and row['price'] is not None and quote_eligible(symbol, row['timestamp'], row['received_at'], row['eligible'], now,market=market))
            status = ('waiting' if row['price'] is None else 'error' if row['error'] else
                      'closing' if eligible and market['state'] == 'closed' else
                      market['state'] if market['state'] != 'open' else
                      'scheduled' if not eligible and row['eligible'] and now-row['received_at']<INTERVAL+60 and row['timestamp']>=market['opens_at'] else
                      'stale' if now - row['timestamp'] > 1800 or row['timestamp'] < market['opens_at'] else
                      'ready' if eligible else 'unconfirmed')
            try:
                snapshot = json.loads(row['indicator_snapshot']) if row.get('indicator_snapshot') else None
            except (ValueError, TypeError):
                snapshot = None
            if not isinstance(snapshot, dict):
                snapshot = None
            indicators_ready = bool(snapshot and not snapshot.get('error') and all(snapshot.get(k) is not None for k in ('rsi', 'volume', 'drawdown', 'ma_distance')))
            indicator_day = snapshot.get('day') if snapshot else None
            quotes.append(dict(symbol=symbol, mode='market', price=row['price'], timestamp=row['timestamp'],
                               received_at=row['received_at'], eligible=int(eligible), source=self.source,
                               status=status, market=market, next_quote_at=row['next_quote'], next_indicator_at=row['next_history'],
                               error=row['error'], delay_seconds=max(0, now-row['timestamp']) if row['timestamp'] else None,
                               indicators_ready=indicators_ready, indicator_day=indicator_day,
                               history_error=row.get('history_error') or (snapshot.get('error') if snapshot else '') or ''))
            if not eligible:
                skipped.append(symbol)
        stamp = max((row['received_at'] for row in rows), default=0)
        return dict(quotes=quotes, last_check=dict(timestamp=stamp, checked=sum(row['price'] is not None for row in quotes),
                    failures=failures, errors=errors, skipped=skipped) if stamp else None)
