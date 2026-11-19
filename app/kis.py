from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
import os
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener
from security import RateLimiter


READ_ENDPOINTS = {
    '/uapi/domestic-stock/v1/quotations/inquire-price': 'FHKST01010100',
    '/uapi/overseas-price/v1/quotations/price': 'HHDFS00000300',
    '/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice': 'FHKST03010100',
    '/uapi/overseas-price/v1/quotations/dailyprice': 'HHDFS76240000',
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class KisClient:
    name = '한국투자증권 KIS'
    source = 'kis'
    def __init__(self, key, secret, mode):
        self.key = key
        self.secret = secret
        self.base = ('https://openapivts.koreainvestment.com:29443' if mode == 'paper'
                     else 'https://openapi.koreainvestment.com:9443')
        self.lock = threading.Lock()
        self.token = ''
        self.expires = 0
        self.last_issue = float('-inf')
        self.quotes = {}
        self.quote_lock = threading.Lock()
        self.history_lock = threading.Lock()
        self.budget = RateLimiter()
        self.http = build_opener(NoRedirect())
        self.request_lock = threading.Lock()
        self.last_request = float('-inf')

    @classmethod
    def from_env(cls):
        key, secret = (os.getenv(name, '').strip() for name in ('KIS_APP_KEY', 'KIS_APP_SECRET'))
        mode = os.getenv('KIS_MODE', 'real')
        if bool(key) != bool(secret) or mode not in ('real', 'paper'):
            raise ValueError('KIS_APP_KEY, KIS_APP_SECRET 및 KIS_MODE(real 또는 paper)를 확인하세요.')
        return cls(key, secret, mode) if key else None

    def request(self, path, headers, body=None):
        endpoint = path.split('?', 1)[0]
        if endpoint != '/oauth2/tokenP' and (body is not None or endpoint not in READ_ENDPOINTS):
            raise ValueError('허용되지 않은 KIS 요청입니다.')
        if endpoint == '/oauth2/tokenP' and (path != endpoint or body is None):
            raise ValueError('허용되지 않은 인증 요청입니다.')
        if not self.budget.allow('all', 30, 60):
            raise ValueError('시세 조회 한도에 도달했습니다. 잠시 후 다시 확인하세요.')
        request = Request(self.base + path, data=body, headers=headers)
        with self.request_lock:
            delay = 1 - (time.monotonic() - self.last_request)
            if delay > 0:
                time.sleep(delay)
            self.last_request = time.monotonic()
            try:
                with self.http.open(request, timeout=10) as response:
                    payload = response.read(2_000_001)
                    if len(payload) > 2_000_000:
                        raise ValueError
                    result = json.loads(payload)
                    if not isinstance(result, dict):
                        raise ValueError
                    return result
            except (OSError, ValueError):
                raise ValueError('한국투자증권 API 연결에 실패했습니다. 키와 네트워크를 확인하세요.') from None

    def authorization(self):
        with self.lock:
            now = time.monotonic()
            if now < self.expires:
                return 'Bearer ' + self.token
            if now - self.last_issue < 60:
                raise ValueError('KIS 토큰 발급을 다시 시도하려면 잠시 기다려 주세요.')
            self.last_issue = now
            body = json.dumps(dict(grant_type='client_credentials', appkey=self.key,
                                   appsecret=self.secret)).encode()
            result = self.request('/oauth2/tokenP', {'content-type': 'application/json'}, body)
            token = result.get('access_token')
            if not isinstance(token, str) or not token:
                raise ValueError('KIS 토큰을 발급받지 못했습니다. 앱키와 실행 모드를 확인하세요.')
            self.token = token
            self.expires = now + max(0, int(result.get('expires_in', 86400)) - 60)
            return 'Bearer ' + self.token

    def query(self, path, tr_id, params):
        if READ_ENDPOINTS.get(path) != tr_id:
            raise ValueError('허용되지 않은 KIS 시세 요청입니다.')
        headers = dict(authorization=self.authorization(), appkey=self.key,
                       appsecret=self.secret, tr_id=tr_id, custtype='P')
        data = self.request(path + '?' + urlencode(params), headers)
        if data.get('rt_cd') != '0':
            raise ValueError(f"KIS 시세를 조회할 수 없습니다. 응답 코드: {data.get('msg_cd', '없음')}")
        return data

    def quote(self, symbol):
        # Share results across accounts and coalesce concurrent calls.
        with self.quote_lock:
            now = time.monotonic()
            cached = self.quotes.get(symbol)
            if cached and now - cached[0] < 30:
                if cached[1] is None:
                    raise ValueError('이 종목의 시세 조회에 실패했습니다. 잠시 후 다시 확인하세요.')
                return dict(cached[1])
            self.quotes[symbol] = (now, None)
            if len(self.quotes) > 256:
                del self.quotes[next(iter(self.quotes))]
            result = self._quote(symbol)
            self.quotes[symbol] = (time.monotonic(), result)
            return dict(result)

    def _quote(self, symbol):
        if symbol.isdigit():
            result = self.query('/uapi/domestic-stock/v1/quotations/inquire-price', 'FHKST01010100',
                                dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=symbol))
            price = result['output']['stck_prpr']
        else:
            result = self.query('/uapi/overseas-price/v1/quotations/price', 'HHDFS00000300',
                                dict(AUTH='', EXCD='NAS', SYMB=symbol))
            price = result['output']['last']
        return dict(price=price, timestamp=time.time())

    def history(self, symbol):
        with self.history_lock:
            return self._history(symbol, int(time.time() // 900))

    @lru_cache(maxsize=64)
    def _history(self, symbol, cache_window):
        domestic = symbol.isdigit()
        # Use the earlier US Eastern offset so the current session is excluded even around DST midnight.
        offset = 9 if domestic else -5
        today = datetime.now(timezone(timedelta(hours=offset))).date()
        end = today - timedelta(days=1)
        start = today - timedelta(days=90)
        prices = {}
        while end >= start:
            end_text = end.strftime('%Y%m%d')
            if domestic:
                data = self.query('/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice',
                                  'FHKST03010100', dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=symbol,
                                  FID_INPUT_DATE_1=start.strftime('%Y%m%d'), FID_INPUT_DATE_2=end_text,
                                  FID_PERIOD_DIV_CODE='D', FID_ORG_ADJ_PRC='1'))
                date_key, price_key = 'stck_bsop_date', 'stck_clpr'
            else:
                data = self.query('/uapi/overseas-price/v1/quotations/dailyprice', 'HHDFS76240000',
                                  dict(AUTH='', EXCD='NAS', SYMB=symbol, GUBN='0', BYMD=end_text, MODP='0'))
                date_key, price_key = 'xymd', 'clos'
            page = {}
            for row in data.get('output2') or []:
                if not row.get(date_key) or not row.get(price_key):
                    continue
                try:
                    day = date.fromisoformat(row[date_key])
                    price = Decimal(row[price_key])
                except (ValueError, InvalidOperation):
                    continue
                if day <= end and price.is_finite() and price > 0:
                    page[day] = str(price)
            if not page:
                break
            prices.update((day.isoformat(), price) for day, price in page.items() if day >= start)
            end = min(page) - timedelta(days=1)
        if not prices:
            raise ValueError('이 종목의 완료된 거래일 시세가 없습니다. 종목 코드와 거래소를 확인하세요.')
        return tuple(sorted(prices.items()))
