"""Independent rising/falling signal conditions on completed daily bars only."""
from math import isfinite

METRICS = {'rsi', 'price_ma', 'ma_cross', 'volume'}


def validate(params):
    if not isinstance(params, dict) or set(params) != {'rise', 'fall'}:
        raise ValueError('상승 신호와 하락 신호 설정을 확인하세요.')
    clean = {}
    for side in ('rise', 'fall'):
        value = params[side]
        if not isinstance(value, dict) or set(value) != METRICS | {'enabled'} or type(value['enabled']) is not bool:
            raise ValueError('신호 설정 형식이 올바르지 않습니다.')
        result = {'enabled': value['enabled']}
        for metric in ('rsi', 'price_ma', 'ma_cross', 'volume'):
            fields = {'rsi': {'value': (0, 100)}, 'price_ma': {'period': (2, 250)},
                      'ma_cross': {'fast': (2, 249), 'slow': (3, 250)}, 'volume': {'ratio': (1, 5)}}[metric]
            row = value[metric]
            if not isinstance(row, dict) or set(row) != set(fields) | {'enabled'} or type(row['enabled']) is not bool:
                raise ValueError('사용할 조건과 슬라이더 값을 확인하세요.')
            result[metric] = {'enabled': row['enabled']}
            for key, (low, high) in fields.items():
                number = row[key]
                if isinstance(number, bool) or not isinstance(number, (int, float)) or not isfinite(number) or not low <= number <= high:
                    raise ValueError('슬라이더 값이 허용 범위를 벗어났습니다.')
                if metric in ('price_ma', 'ma_cross') and number != int(number):
                    raise ValueError('평균 가격을 볼 기간은 정수로 입력하세요.')
                result[metric][key] = int(number) if metric in ('price_ma', 'ma_cross') else float(number)
            if metric == 'ma_cross' and row['fast'] >= row['slow']:
                raise ValueError('짧은 평균 기간은 긴 평균 기간보다 작아야 합니다.')
        if result['enabled'] and not any(result[key]['enabled'] for key in ('rsi', 'price_ma', 'ma_cross')):
            raise ValueError('상승·하락 방향을 판단할 가격 또는 주가 온도 조건을 하나 이상 켜 주세요. 거래량만으로 방향을 알 수는 없어요.')
        clean[side] = result
    if not any(value['enabled'] for value in clean.values()):
        raise ValueError('상승 또는 하락 신호를 하나 이상 켜 주세요.')
    return clean


def describe(config, side):
    c = config[side]
    if not c['enabled']:
        return '사용하지 않음'
    parts = []
    if c['price_ma']['enabled']:
        parts.append(f"종가가 {c['price_ma']['period']}일 평균 가격 {'위' if side == 'rise' else '아래'}")
    if c['ma_cross']['enabled']:
        parts.append(f"{c['ma_cross']['fast']}일 평균이 {c['ma_cross']['slow']}일 평균 {'위' if side == 'rise' else '아래'}")
    if c['rsi']['enabled']:
        parts.append(f"주가 온도 {c['rsi']['value']:g}점 {'이상' if side == 'rise' else '이하'}")
    if c['volume']['enabled']:
        parts.append(f"거래량이 이전 20일 평균의 {c['volume']['ratio']:g}배 이상")
    return ' 그리고 '.join(parts)


def _rsi(prices):
    if len(prices) < 15:
        return None
    changes = [b-a for a, b in zip(prices[:14], prices[1:15])]
    gain = sum(max(c, 0) for c in changes) / 14
    loss = sum(max(-c, 0) for c in changes) / 14
    for previous, price in zip(prices[14:-1], prices[15:]):
        gain = (gain * 13 + max(price-previous, 0)) / 14
        loss = (loss * 13 + max(previous-price, 0)) / 14
    return 50.0 if gain == loss == 0 else 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)


def decision(params, snapshot, bars):
    rows = [bar for bar in bars if bar['day'] <= snapshot['day']]
    readings = {}
    if not rows or rows[-1]['day'] != snapshot['day']:
        return None, None, {'reason': '장이 끝난 그날의 가격을 기다려요.'}
    try:
        prices = [float(row['price']) for row in rows]
        if any(not isfinite(p) or p <= 0 for p in prices):
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        return None, None, {'reason': '유효한 장 마감 가격이 필요해요.'}

    def match(c, side, previous):
        end = len(rows)-int(previous)
        p = prices[:end]
        checks, values = [], {}
        def compare(a, b):
            return a > b if side == 'rise' else a < b
        if c['price_ma']['enabled']:
            period = c['price_ma']['period']
            if len(p) < period:
                return None, values
            mean = sum(p[-period:])/period
            checks.append(compare(p[-1], mean)); values['평균 가격'] = mean
        if c['ma_cross']['enabled']:
            fast, slow = c['ma_cross']['fast'], c['ma_cross']['slow']
            if len(p) < slow:
                return None, values
            f, s = sum(p[-fast:])/fast, sum(p[-slow:])/slow
            checks.append(compare(f, s)); values.update({'짧은 평균 가격': f, '긴 평균 가격': s})
        if c['rsi']['enabled']:
            rsi = _rsi(p)
            if rsi is None:
                return None, values
            threshold = c['rsi']['value']
            checks.append(rsi >= threshold if side == 'rise' else rsi <= threshold); values['주가 온도'] = rsi
        if c['volume']['enabled']:
            if end < 21:
                return None, values
            try:
                volumes = [float(row['volume']) for row in rows[end-21:end]]
                if any(not isfinite(v) or v < 0 for v in volumes) or sum(volumes[:-1]) <= 0:
                    return None, values
            except (KeyError, ValueError, TypeError, OverflowError):
                return None, values
            ratio = volumes[-1]/(sum(volumes[:-1])/20)
            checks.append(ratio >= c['volume']['ratio']); values['거래 관심도'] = ratio
        return all(checks), values

    hits = []
    for side in ('rise', 'fall'):
        c = params[side]
        if not c['enabled']:
            hits.append(False)
            continue
        current, values = match(c, side, False)
        previous, _ = match(c, side, True)
        readings[side] = values
        hits.append(None if current is None or previous is None else current and not previous)
    if None in hits:
        readings['reason'] = '선택한 조건의 이전·현재 일봉이 모두 준비될 때까지 기다려요.'
    return *hits, readings
