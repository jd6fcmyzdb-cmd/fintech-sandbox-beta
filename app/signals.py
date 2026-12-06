"""Independent rising/falling signal conditions on completed daily bars only."""
from math import isfinite
from decimal import Decimal

METRICS = {'rsi', 'price_ma', 'ma_cross', 'volume'}
TREND_DEFAULT = {'enabled': False, 'value': 25}
RETURN_DEFAULT = {'enabled': False, 'take_profit': 10.0, 'stop_loss': 5.0, 'profit_enabled': True, 'loss_enabled': True}


def direction_params(config):
    direction = config['direction']
    return {side:dict((k,v) for k,v in config.items() if k not in ('direction','returns','parts')) | {'enabled': side == direction}
            for side in ('rise', 'fall')}


def validate_trade(params):
    if not isinstance(params, dict) or set(params) != {'buy', 'sell'}:
        raise ValueError('매수 또는 매도 조건을 설정하세요.')
    result = {}
    for action in ('buy', 'sell'):
        config = params[action]
        if not isinstance(config, dict) or config.get('direction') not in ('rise', 'fall') or type(config.get('enabled')) is not bool:
            raise ValueError('매수·매도의 판단 방향과 사용할 조건을 확인하세요.')
        if any(not isinstance(config.get(k),dict) for k in METRICS) or ('adx' in config and not isinstance(config['adx'],dict)):
            raise ValueError('지표 설정 형식을 확인하세요.')
        parts=config.get('parts',1)
        if type(parts) is not int or not 1<=parts<=5:raise ValueError('분할 횟수는 1~5회로 설정하세요.')
        direction = config['direction']
        band=config.get('returns', RETURN_DEFAULT)
        if not isinstance(band,dict) or set(band)!=set(RETURN_DEFAULT) or any(type(band[k]) is not bool for k in ('enabled','profit_enabled','loss_enabled')):
            raise ValueError('수익·손실 알림 설정을 확인하세요.')
        for key,maximum in [('take_profit',200),('stop_loss',99)]:
            if isinstance(band[key],bool) or not isinstance(band[key],(int,float)) or not isfinite(band[key]) or not .1 <= band[key] <= maximum:
                raise ValueError('수익·손실 비율이 허용 범위를 벗어났어요.')
        if not config['enabled']:band=dict(band,enabled=False)
        if band['enabled'] and (action=='buy' or not (band['profit_enabled'] or band['loss_enabled'])):
            raise ValueError('수익·손실 알림은 매도 조건에서 하나 이상 선택하세요.')
        technical=any(config.get(k,{}).get('enabled') for k in ('price_ma','rsi','ma_cross','adx'))
        if config['enabled'] and not technical and config['volume']['enabled']:
            raise ValueError('거래량만으로 방향을 판단할 수 없어요. 다른 지표를 켜거나 거래량을 꺼 주세요.')
        check=direction_params(config)
        if not config['enabled']:
            check[direction]['enabled']=False
            other='fall' if direction=='rise' else 'rise'
            check[other]['enabled']=True;check[other]['price_ma']=dict(config['price_ma'],enabled=True)
        if band['enabled'] and not technical:
            check[direction]['price_ma']=dict(config['price_ma'],enabled=True)
        clean=validate(check)[direction]
        if band['enabled'] and not technical:clean['price_ma']['enabled']=False
        if not config['enabled']:
            for metric in ('price_ma','rsi','ma_cross','volume','adx'):clean[metric]['enabled']=False
        result[action] = dict(clean,direction=direction,returns=dict(band),parts=parts)
    if not any(c['enabled'] for c in result.values()):raise ValueError('매수 또는 매도 조건을 하나 이상 설정하세요.')
    if result['buy'] == result['sell']:
        raise ValueError('매수와 매도에 서로 다른 조건을 설정하세요.')
    return result


def trade_decision(params, snapshot, bars):
    hits, readings = [], {}
    for action in ('buy', 'sell'):
        config = params[action]
        if not config['enabled'] or not any(config.get(k,{}).get('enabled') for k in ('price_ma','rsi','ma_cross','adx')):
            hits.append(False);readings[action]={};continue
        buy, sell, detail = decision(direction_params(config), snapshot, bars)
        hits.append(buy if config['direction'] == 'rise' else sell)
        readings[action] = detail.get(config['direction'], {})
        if detail.get('reason'):
            readings['reason'] = detail['reason']
    return *hits, readings


def describe_trade(params, action):
    config = params[action]
    if not config['enabled']:return '사용하지 않음'
    technical=any(config.get(k,{}).get('enabled') for k in ('price_ma','rsi','ma_cross','adx'))
    text=describe(direction_params(config), config['direction']) if technical else ''
    band=config.get('returns',RETURN_DEFAULT)
    if band['enabled']:
        parts=[]
        if band['profit_enabled']:parts.append(f"매수가 대비 +{band['take_profit']:g}%")
        if band['loss_enabled']:parts.append(f"매수가 대비 −{band['stop_loss']:g}%")
        text+=(' 또는 ' if text else '')+' / '.join(parts)+' 도달'
    if config.get('parts',1)>1:text+=' · 새 신호마다 '+str(config['parts'])+'회 분할 중 1회씩'
    return text


def return_match(config, price, average):
    band=config.get('returns', RETURN_DEFAULT)
    if not band['enabled'] or average is None or average <= 0:
        return False, {}
    pct=(float(price)/float(average)-1)*100
    base=Decimal(str(average));current=Decimal(str(price))
    profit=base*(1+Decimal(str(band['take_profit']))/100)
    loss=base*(1-Decimal(str(band['stop_loss']))/100)
    hit=(band['profit_enabled'] and current>=profit) or (band['loss_enabled'] and current<=loss)
    return hit,dict(average=str(average),return_pct=pct,take_profit_price=str(profit),stop_loss_price=str(loss))


def validate(params):
    if not isinstance(params, dict) or set(params) != {'rise', 'fall'}:
        raise ValueError('상승 신호와 하락 신호 설정을 확인하세요.')
    clean = {}
    for side in ('rise', 'fall'):
        value = params[side]
        if not isinstance(value, dict) or set(value) not in (METRICS | {'enabled'}, METRICS | {'enabled', 'adx'}) or type(value['enabled']) is not bool:
            raise ValueError('신호 설정 형식이 올바르지 않습니다.')
        result = {'enabled': value['enabled']}
        for metric in ('rsi', 'price_ma', 'ma_cross', 'volume', 'adx'):
            fields = {'rsi': {'value': (0, 100)}, 'price_ma': {'period': (2, 250)},
                      'ma_cross': {'fast': (2, 249), 'slow': (3, 250)}, 'volume': {'ratio': (1, 5)},
                      'adx': {'value': (5, 60)}}[metric]
            row = value.get(metric, TREND_DEFAULT)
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
        if result['enabled'] and not any(result[key]['enabled'] for key in ('rsi', 'price_ma', 'ma_cross', 'adx')):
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
        parts.append(f"종가가 {c['price_ma']['period']}일 이동평균선(SMA) {'위' if side == 'rise' else '아래'}")
    if c['ma_cross']['enabled']:
        parts.append(f"{c['ma_cross']['fast']}일 단기 SMA가 {c['ma_cross']['slow']}일 장기 SMA {'위' if side == 'rise' else '아래'}")
    if c['rsi']['enabled']:
        parts.append(f"주가 온도(RSI 14) {c['rsi']['value']:g}점 {'이상' if side == 'rise' else '이하'}")
    if c['volume']['enabled']:
        parts.append(f"거래량이 이전 20일 평균의 {c['volume']['ratio']:g}배 이상")
    if c.get('adx', TREND_DEFAULT)['enabled']:
        parts.append(f"추세 강도 ADX(14) {c['adx']['value']:g} 이상, " + ('+DI > −DI' if side == 'rise' else '−DI > +DI'))
    return ' 그리고 '.join(parts)


def _dmi(rows, period=14):
    """Wilder TR/DM smoothing and ADX; never substitute close for missing H/L."""
    result = [None] * len(rows)
    candles = []
    for row in rows:
        try:
            candle = (float(row['high']), float(row['low']), float(row['price']))
            if not all(isfinite(v) and v > 0 for v in candle) or not candle[1] <= candle[2] <= candle[0]:
                raise ValueError()
            candles.append(candle)
        except (KeyError, ValueError, TypeError, OverflowError):
            candles.append(None)
    tr_sum = plus_sum = minus_sum = 0.0
    dx_seed = []
    adx = None
    count = 0
    for i in range(1, len(candles)):
        if candles[i] is None or candles[i-1] is None:
            tr_sum = plus_sum = minus_sum = 0.0
            dx_seed = []; adx = None; count = 0
            continue
        count += 1
        high, low, close = candles[i]
        old_high, old_low, old_close = candles[i-1]
        up, down = high-old_high, old_low-low
        tr = max(high-low, abs(high-old_close), abs(low-old_close))
        plus, minus = (up if up > down and up > 0 else 0.0), (down if down > up and down > 0 else 0.0)
        if count <= period:
            tr_sum += tr; plus_sum += plus; minus_sum += minus
        else:
            tr_sum = tr_sum-tr_sum/period+tr
            plus_sum = plus_sum-plus_sum/period+plus
            minus_sum = minus_sum-minus_sum/period+minus
        if count < period:
            continue
        positive = 100*plus_sum/tr_sum if tr_sum else 0.0
        negative = 100*minus_sum/tr_sum if tr_sum else 0.0
        total = positive+negative
        dx = 100*abs(positive-negative)/total if total else 0.0
        if adx is None:
            dx_seed.append(dx)
            if len(dx_seed) == period:
                adx = sum(dx_seed)/period
        else:
            adx = (adx*(period-1)+dx)/period
        if adx is not None:
            result[i] = {'adx': adx, 'plus_di': positive, 'minus_di': negative}
    return result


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
    trend = _dmi(rows) if any(c.get('adx', TREND_DEFAULT)['enabled'] for c in params.values() if c['enabled']) else None

    def match(c, side, previous):
        end = len(rows)-int(previous)
        p = prices[:end]
        checks, values = [], {}
        def compare(a, b):
            return a > b if side == 'rise' else a < b
        if c.get('adx', TREND_DEFAULT)['enabled']:
            dmi = trend[end-1] if end > 0 else None
            if dmi is None:
                return None, values
            checks.append(dmi['adx'] >= c['adx']['value'] and compare(dmi['plus_di'], dmi['minus_di']))
            values.update(dmi)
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
