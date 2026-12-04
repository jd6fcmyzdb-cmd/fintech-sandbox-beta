"""Daily indicators and strict, versioned user conditions. No future-bar access."""
from datetime import date, timedelta
from math import isfinite

LIMITS = {'rsi': (0, 100), 'volume': (1, 5), 'drawdown': (0, 60), 'ma_distance': (0, 30)}


def validate_config(value):
    if not isinstance(value, dict) or set(value) != {'join', 'conditions'} or value['join'] not in ('all', 'any'):
        raise ValueError('조건 결합 방식을 확인하세요.')
    rows = value['conditions']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4:
        raise ValueError('지표를 1~4개 선택하세요.')
    clean, names = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'metric', 'op', 'value'}:
            raise ValueError('지표 조건 형식을 확인하세요.')
        metric, op, threshold = row['metric'], row['op'], row['value']
        if not isinstance(metric, str) or metric not in LIMITS or metric in names:
            raise ValueError('지원 지표를 중복 없이 선택하세요.')
        if op not in (('le', 'ge') if metric == 'rsi' else ('ge',)) or isinstance(threshold, bool):
            raise ValueError('지표 비교 조건을 확인하세요.')
        try:
            threshold = float(threshold)
        except (ValueError, TypeError, OverflowError):
            raise ValueError('지표 값에 유효한 숫자를 입력하세요.') from None
        low, high = LIMITS[metric]
        if not isfinite(threshold) or not low <= threshold <= high:
            raise ValueError('슬라이더 범위 안의 값을 선택하세요.')
        names.add(metric)
        clean.append(dict(metric=metric, op=op, value=threshold))
    return dict(join=value['join'], conditions=clean)


def describe(config):
    parts = []
    for row in config['conditions']:
        value = format(row['value'], 'g')
        metric = row['metric']
        if metric == 'rsi':
            parts.append(f"주가 온도(RSI 14) {value}점 {'이하' if row['op'] == 'le' else '이상'}")
        elif metric == 'volume':
            parts.append(f'거래량이 이전 20거래일 평균의 {value}배 이상')
        elif metric == 'drawdown':
            parts.append(f'52주 최고가보다 {value}% 이상 하락')
        else:
            parts.append(f'20거래일 이동평균가(SMA)보다 {value}% 이상 아래')
    return (' 그리고 ' if config['join'] == 'all' else ' 또는 ').join(parts)


def matches(config, snapshot):
    """Unknown input never counts as a hit, even when other OR terms match."""
    results = []
    for row in config['conditions']:
        value = snapshot.get(row['metric'])
        if not isinstance(value, (int, float)) or not isfinite(value):
            return None
        results.append(value <= row['value'] if row['op'] == 'le' else value >= row['value'])
    return all(results) if config['join'] == 'all' else any(results)


def readings(config, snapshot):
    labels = {'rsi': ('RSI(14)', '점'), 'volume': ('거래량', '배'),
              'drawdown': ('고점 대비 하락', '%'), 'ma_distance': ('평균가 대비 아래', '%')}
    return ' · '.join(f"{labels[row['metric']][0]} {snapshot[row['metric']]:.1f}{labels[row['metric']][1]}"
                      for row in config['conditions'])


def calculate_series(bars):
    """Wilder RSI(14), prior-20-day volume, rolling-365-day high, SMA20.

    Bars are validated, strictly chronological, completed trading days. Highs
    and volume may be unavailable for a legacy provider; those metrics stay null.
    """
    results, gain, loss = [], None, None
    prices = [float(bar['price']) for bar in bars]
    days = [date.fromisoformat(bar['day']) for bar in bars]
    for i, bar in enumerate(bars):
        if i == 14:
            changes = [prices[j] - prices[j-1] for j in range(1, 15)]
            gain = sum(max(change, 0) for change in changes) / 14
            loss = sum(max(-change, 0) for change in changes) / 14
        elif i > 14:
            change = prices[i] - prices[i-1]
            gain = (gain * 13 + max(change, 0)) / 14
            loss = (loss * 13 + max(-change, 0)) / 14
        rsi = None if gain is None else (50.0 if gain == loss == 0 else 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss))
        mean = sum(prices[i-19:i+1]) / 20 if i >= 19 else None
        previous = bars[i-20:i] if i >= 20 else []
        volume = None
        if len(previous) == 20 and bar.get('volume') is not None and all(row.get('volume') is not None for row in previous):
            average_volume = sum(float(row['volume']) for row in previous) / 20
            if average_volume > 0:
                volume = float(bar['volume']) / average_volume
        window = [row for row, day in zip(bars[:i+1], days[:i+1]) if day >= days[i] - timedelta(days=364)]
        high = None
        if days[0] <= days[i] - timedelta(days=364) and all(row.get('high') is not None for row in window):
            high = max(float(row['high']) for row in window)
        results.append(dict(day=bar['day'], price=bar['price'], rsi=rsi, volume=volume,
                            drawdown=(1 - prices[i] / high) * 100 if high else None,
                            ma_distance=(1 - prices[i] / mean) * 100 if mean else None,
                            high_52w=high, ma20=mean))
    return results
