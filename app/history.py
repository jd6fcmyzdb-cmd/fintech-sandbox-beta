from datetime import date, timedelta
from math import sin


SAMPLE_PRICES = {'005930': 75000, '000660': 180000, 'TSLA': 250}


def sample_history(symbol):
    base = SAMPLE_PRICES.get(symbol)
    if base is None:
        raise ValueError('예제 시세는 삼성전자, SK하이닉스, 테슬라에서 사용할 수 있습니다.')
    today = date.today()
    days = [today - timedelta(days=offset) for offset in range(90, 0, -1)]
    trading_days = [day for day in days if day.weekday() < 5]
    return tuple((day.isoformat(), str(round(base * (1 + 0.08 * sin(i / 5) + 0.002 * i), 2)))
                 for i, day in enumerate(trading_days))
