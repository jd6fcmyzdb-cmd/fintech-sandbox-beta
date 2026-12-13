from collections import OrderedDict
from datetime import datetime
from math import isfinite
import re
import threading
import time
from security import RateLimiter


def optional_number(value, minimum):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) and value >= minimum else None


class YahooClient:
    name = 'Yahoo Finance · yfinance'
    source = 'yahoo'

    def __init__(self):
        self.lock = threading.Lock()
        self.cache = OrderedDict()
        self.budget = RateLimiter()

    @staticmethod
    def ticker(symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r'(?:\d{6}|[A-Z]{1,5}(?:[.-][A-Z]{1,2})?)', symbol):
            raise ValueError('올바른 종목 코드를 입력하세요.')
        return symbol + '.KS' if symbol.isdigit() else symbol.replace('.', '-')

    def cached(self, operation, symbol, ttl):
        ticker = self.ticker(symbol)
        key = operation, ticker
        with self.lock:
            cached = self.cache.get(key)
            if cached and time.monotonic() < cached[0]:
                if cached[1] is None:
                    raise ValueError('Yahoo 시세 조회에 실패했습니다. 1분 후 다시 확인하세요.')
                return cached[1]
            if not self.budget.allow('all', 12, 60):
                raise ValueError('Yahoo 조회 한도에 도달했습니다. 잠시 후 다시 확인하세요.')
            # Cache failures too so repeated requests cannot hammer the upstream.
            self.cache[key] = (time.monotonic() + 60, None)
            self.cache.move_to_end(key)
            while len(self.cache) > 128:
                self.cache.popitem(last=False)
            result = self.fetch(ticker, operation)
            self.cache[key] = (time.monotonic() + ttl, result)
            return result

    def fetch(self, ticker, operation):
        import yfinance
        try:
            stock = yfinance.Ticker(ticker)
            kwargs = dict(period='5d' if operation == 'quote' else '2y' if operation in ('bars','bars_repair') else '3mo',
                          interval='5m' if operation == 'quote' else '1d', auto_adjust=False, actions=False, timeout=10)
            if operation == 'bars_repair':
                kwargs['repair'] = True
            frame = stock.history(**kwargs)
            metadata = stock.get_history_metadata()
            currency = 'KRW' if ticker.endswith('.KS') else 'USD'
            if metadata.get('currency') != currency or metadata.get('symbol') != ticker:
                raise ValueError
            series = frame.sort_index()['Close'].dropna()
            series = series[series.map(lambda price: isfinite(price) and price > 0)]
            if series.empty:
                raise ValueError
            received = time.time()
            if operation == 'quote':
                timestamp = series.index[-1].timestamp()
                if not 0 < timestamp <= received + 60:
                    raise ValueError
                regular = metadata.get('currentTradingPeriod', {}).get('regular', {})
                start = regular.get('start')
                end = regular.get('end')
                if hasattr(start, 'timestamp'):
                    start = start.timestamp()
                if hasattr(end, 'timestamp'):
                    end = end.timestamp()
                market_open = (start <= received < end
                               if 'start' in regular and 'end' in regular else None)
                eligible = 0 <= received - timestamp <= 1800 and market_open is not False
                return dict(price=str(series.iloc[-1]), timestamp=timestamp, received_at=received,
                            eligible=eligible, currency=currency)
            today = datetime.now(series.index.tz).date()
            end = metadata.get('currentTradingPeriod', {}).get('regular', {}).get('end')
            end = end.timestamp() if hasattr(end, 'timestamp') else end
            settled = bool(end and received >= end + 1800
                           and datetime.fromtimestamp(end, series.index.tz).date() == today)
            if operation in ('bars','bars_repair'):
                rows = []
                for stamp, row in frame.sort_index().iterrows():
                    if stamp.date() > today or (stamp.date() == today and not settled):
                        continue
                    close = float(row['Close'])
                    if not isfinite(close) or close <= 0:
                        raise ValueError
                    high, volume = optional_number(row.get('High'), close), optional_number(row.get('Volume'), 0)
                    low = optional_number(row.get('Low'), 0)
                    adjusted = optional_number(row.get('Adj Close'), 0)
                    if adjusted is not None and adjusted <= 0:
                        adjusted = None
                    if low is not None and (low <= 0 or low > close):
                        low = None
                    bar = dict(day=stamp.date().isoformat(), price=str(close),
                               high=str(high) if high is not None else None,
                               low=str(low) if low is not None else None,
                               volume=str(volume) if volume is not None else None)
                    bar['adjusted_close'] = str(adjusted) if adjusted is not None else None
                    if end and datetime.fromtimestamp(end, series.index.tz).date() == stamp.date():
                        bar['as_of'] = end
                    rows.append(bar)
                if not rows:
                    raise ValueError
                return tuple(rows)
            rows = tuple((stamp.date().isoformat(), str(price)) for stamp, price in series.items()
                         if stamp.date() < today or (stamp.date() == today and settled))
            if not rows:
                raise ValueError
            return rows
        except Exception:
            raise ValueError('Yahoo에서 이 종목의 시세를 받지 못했습니다. 종목 코드와 네트워크를 확인하세요.') from None

    def quote(self, symbol):
        result = dict(self.cached('quote', symbol, 60))
        result['eligible'] = result['eligible'] and 0 <= time.time() - result['timestamp'] <= 1800
        return result

    def history(self, symbol):
        return self.cached('history', symbol, 900)

    def daily_bars(self, symbol):
        return self.cached('bars', symbol, 900)

    def repair_daily_bars(self, symbol):
        # Provider-backed reconstruction of missing/bad OHLC; never fill gaps with zero.
        return self.cached('bars_repair', symbol, 3600)
