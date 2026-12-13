"""Read-only historical signal replay. Never creates trades or sends notifications."""
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
import json
from catalog import BY_SYMBOL, supported_symbol
import signals
from tranches import execute as execute_tranche
from paper import VISIBLE, validate

LABELS = {'signal_buy':'매수 신호 발생', 'signal_sell':'매도 신호 발생', 'fill_buy':'가상 매수', 'fill_sell':'가상 매도'}


def buy_hold_path(points, currency):
    """Same first/last observations and capital as the strategy; price return only."""
    initial=Decimal('1000000' if currency=='KRW' else '1000')
    if not points:return dict(points=[],summary=None)
    first=Decimal(str(points[0]['price']))
    if not first.is_finite() or first<=0:raise ValueError('비교 가격이 올바르지 않아요.')
    peak=initial;drawdown=Decimal(0);result=[]
    for point in points:
        price=Decimal(str(point['price']))
        if not price.is_finite() or price<=0:raise ValueError('비교 가격이 올바르지 않아요.')
        equity=initial*price/first;peak=max(peak,equity);drawdown=min(drawdown,(equity/peak-1)*100)
        result.append(dict(equity=str(equity),return_pct=str((equity/initial-1)*100),max_drawdown_pct=str(drawdown)))
    return dict(points=result,summary=dict(result[-1],initial=str(initial),currency=currency,
                start=points[0]['day'],end=points[-1]['day'],bars=len(points),
                basis='same_window_first_close',dividends=False,fees=0,fractional=True))


def portfolio_path(points, events, currency, params=None):
    """Illustrative close-price execution, fractional units, no fees; no DB writes."""
    initial=Decimal('1000000' if currency=='KRW' else '1000')
    cash=initial;quantity=Decimal(0);cost=Decimal(0);trades=0;plan={};params=params or {}
    benchmark=buy_hold_path(points,currency)
    by_day={}
    for event in events:by_day.setdefault(event['day'],[]).append(event)
    path=[];annotated=[];peak=initial;drawdown=Decimal(0);cycles=0
    for point in points:
        price=Decimal(point['price']);daily=by_day.get(point['day'],[])
        sides={e['kind'] for e in daily};action=''
        if len(sides)>1:action='매수·매도 동시 신호 · 가상 거래 생략'
        elif sides:
            side='buy' if 'signal_buy' in sides else 'sell'
            cash,quantity,cost,plan,filled,action,_=execute_tranche(side,price,cash,quantity,cost,params,plan)
            trades+=int(filled)
            if filled and side=='sell' and quantity==0:cycles+=1
        equity=cash+quantity*price
        peak=max(peak,equity);drawdown=min(drawdown,(equity/peak-1)*100)
        account=dict(max_drawdown_pct=str(drawdown),completed_cycles=cycles,equity=str(equity),cash=str(cash),quantity=str(quantity),return_pct=str((equity/initial-1)*100),trades=trades,action=action)
        path.append(dict(point,account=account,buy_hold=benchmark['points'][len(path)]))
        annotated.extend(dict(e,account=account) for e in daily)
    comparison=None
    if path:
        final=path[-1]['account'];hold=benchmark['summary']
        comparison=dict(strategy_return_pct=final['return_pct'],buy_hold_return_pct=hold['return_pct'],
                        excess_return_pp=str(Decimal(final['return_pct'])-Decimal(hold['return_pct'])),
                        strategy_max_drawdown_pct=final['max_drawdown_pct'],buy_hold_max_drawdown_pct=hold['max_drawdown_pct'],
                        strategy_equity=final['equity'],buy_hold_equity=hold['equity'],
                        completed_cycles=cycles,trades=trades,start=hold['start'],end=hold['end'],bars=hold['bars'],
                        basis='same_window_first_close',dividends=False,fees=0,
                        note='같은 기간·시작금으로 첫날 종가에 전량 매수해 보유한 가격 수익률과 비교해요. 배당·세금·수수료·체결 차이는 제외하며 통계적 알파를 뜻하지 않아요.')
    return dict(points=path,events=annotated,benchmark=benchmark['summary'],comparison=comparison,simulation=dict(initial=str(initial),currency=currency,execution='signal_day_close',fractional=True,fees=0,buy_parts=params.get('buy',{}).get('parts',1),sell_parts=params.get('sell',{}).get('parts',1)))


def replay(app, strategy_id, symbol=None, mode='history', today=None, *, draft_config=None, draft_symbols=None):
    if (draft_config is None and (type(strategy_id) is not int or not 0 < strategy_id < 2**63)) or mode not in ('history','records'):
        raise ValueError('차트로 볼 등록 룰을 선택하세요.')
    if draft_config is None:
        with closing(app.db()) as db:
            strategy=db.execute('SELECT config FROM paper_strategies WHERE id=? AND '+VISIBLE,(strategy_id,)).fetchone()
            if not strategy:raise ValueError('내 계정에 등록된 룰만 볼 수 있어요.')
            config=json.loads(strategy['config'])
            symbols=[r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=? ORDER BY symbol',(strategy_id,))]
            symbol=supported_symbol(symbol or (symbols[0] if symbols else None))
            if symbol not in symbols:raise ValueError('이 룰에 등록한 종목을 선택하세요.')
            records=[dict(r) for r in db.execute("SELECT id,kind,observed,created,details FROM paper_events WHERE strategy_id=? AND symbol=? AND kind IN ('signal_buy','signal_sell','fill_buy','fill_sell') ORDER BY observed,id",(strategy_id,symbol))] if mode=='records' else []
    else:
        config=draft_config;symbols=draft_symbols;symbol=supported_symbol(symbol or symbols[0]);records=[]
        if symbol not in symbols:raise ValueError('선택한 종목으로 테스트해 주세요.')
    today=today or datetime.now(ZoneInfo('Asia/Seoul')).date()
    cutoff=(today-timedelta(days=365)).isoformat()
    bars=[dict(b) for b in app.market.daily_history(symbol)[-750:] if b['day']<=today.isoformat()]
    # Keep warm-up bars outside the display window and the original OHLCV data.
    points=[dict(day=b['day'],price=str(b['price'])) for b in bars if b['day']>=cutoff]
    result=dict(strategy_id=strategy_id,symbol=symbol,name=BY_SYMBOL[symbol]['name'],currency=BY_SYMBOL[symbol]['currency'],
                symbols=[dict(symbol=s,name=BY_SYMBOL[s]['name']) for s in symbols],rule_name=config.get('name') or '내 투자룰',mode=mode,points=points,events=[],requested_start=cutoff,
                start=points[0]['day'] if points else None,end=points[-1]['day'] if points else None,
                reference_average=config.get('reference_average'),uses_reference_average=bool(config.get('params',{}).get('sell',{}).get('returns',{}).get('enabled') and config.get('reference_average')),warmup_missing=0,interval='1d',partial=not points or not bars or bars[0]['day']>(today-timedelta(days=358)).isoformat())
    if mode=='records':
        zone=ZoneInfo('Asia/Seoul' if BY_SYMBOL[symbol]['region']=='KR' else 'America/New_York')
        for r in records:
            d=json.loads(r['details']);day=datetime.fromtimestamp(r['observed'],zone).date().isoformat()
            if day<cutoff or day>today.isoformat():continue
            result['events'].append(dict(id=str(r['id']),day=day,kind=r['kind'],label=LABELS[r['kind']],
                price=d.get('execution_price') or d.get('snapshot',{}).get('price'),observed=r['observed'],created=r['created'],
                summary=d.get('summary') or LABELS[r['kind']]))
        return result
    if config['model']!='trade_rule':raise ValueError('과거 신호 재생은 매수·매도 룰에서 이용해 주세요.')
    params=signals.validate_trade(config['params'])
    average=Decimal(config['reference_average']) if config.get('reference_average') else None
    prior_band=False
    for i,bar in enumerate(bars):
        band,reading=signals.return_match(params['sell'],Decimal(str(bar['price'])),average)
        if bar['day']<cutoff:
            prior_band=band;continue
        buy,sell,readings=signals.trade_decision(params,dict(day=bar['day']),bars[:i+1])
        if buy is None or sell is None:result['warmup_missing']+=1
        band_hit=bool(band and not prior_band);prior_band=band
        for action,hit in [('buy',buy),('sell',sell or band_hit)]:
            if not hit:continue
            summaries=[]
            if (buy if action=='buy' else sell):summaries.append(signals.describe_trade({**params,action:{**params[action],'returns':dict(signals.RETURN_DEFAULT)}},action))
            if action=='sell' and band_hit:summaries.append('등록한 평단가 '+str(average)+' 기준 상승·하락 한도 도달')
            result['events'].append(dict(id=bar['day']+'-'+action,day=bar['day'],price=str(bar['price']),kind='signal_'+action,
                                         label=LABELS['signal_'+action],summary=' / '.join(summaries)))
    if all(c['enabled'] for c in params.values()):result.update(portfolio_path(result['points'],result['events'],result['currency'],params))
    return result


def preview(app,data,symbol=None,today=None):
    if not isinstance(data,dict):raise ValueError('현재 설정한 조건을 확인하세요.')
    config=validate(dict(data,simulate=False))
    if config['model']!='trade_rule':raise ValueError('현재 매수·매도 조건으로 테스트해 주세요.')
    symbols=data.get('symbols')
    if not isinstance(symbols,list) or not 1<=len(symbols)<=100:raise ValueError('테스트할 종목을 선택하세요.')
    symbols=[supported_symbol(s) for s in symbols]
    if len(set(symbols))!=len(symbols):raise ValueError('종목을 중복 없이 선택하세요.')
    if len(symbols)>1 and config['params']['sell']['returns']['enabled']:raise ValueError('평단가 기준은 종목 하나로 테스트해 주세요.')
    with closing(app.db()) as db:
        owned={r['symbol'] for r in db.execute('SELECT * FROM holdings') if not dict(r).get('archived')}
    if not set(symbols)<=owned:raise ValueError('내 포트폴리오 종목만 테스트할 수 있어요.')
    result=replay(app,None,symbol,'history',today,draft_config=config,draft_symbols=symbols)
    result['draft']=True
    return result
