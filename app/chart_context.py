"""Only the authenticated account's saved rules and real recorded events."""
from contextlib import closing
from datetime import datetime
import json
from zoneinfo import ZoneInfo
from catalog import BY_SYMBOL
from indicators import describe


def chart_context(app, symbol):
    lines, events = [], []
    zone=ZoneInfo('Asia/Seoul' if BY_SYMBOL[symbol]['region']=='KR' else 'America/New_York')
    def event(key, kind, label, observed, created, price, metrics, **extra):
        return dict(id=key,kind=kind,label=label,observed=observed,created=created,price=price,
                    metrics=metrics,day=datetime.fromtimestamp(observed,zone).date().isoformat(),**extra)
    with closing(app.db()) as db:
        rules=[dict(r) for r in db.execute("SELECT * FROM rules WHERE symbol=? AND mode='market' ORDER BY enabled DESC,id DESC",(symbol,))]
        for r in rules:
            key='rule-'+str(r['id'])
            common=dict(group=key,rule_id=r['id'],active=bool(r['enabled']),created=r['created'])
            config=json.loads(r['config']) if r['config'] else None
            if config:
                for c in config['conditions']:
                    lines.append(dict(common,id=key+'-'+c['metric'],metric=c['metric'],value=c['value'],
                                      label='규칙 #'+str(r['id'])+' · '+describe(dict(join='all',conditions=[c]))))
            else:
                direction='이상' if r['kind'] in ('above','profit') else '이하'
                lines.append(dict(common,id=key,metric='price',value=r['threshold'],label='규칙 #'+str(r['id'])+' · '+r['threshold']+' '+BY_SYMBOL[symbol]['currency']+' '+direction))
        alerts=db.execute("SELECT * FROM alerts WHERE symbol=? AND mode='market' ORDER BY id DESC LIMIT 201",(symbol,)).fetchall()
        for r in alerts[:200]:
            details=json.loads(r['details']) if r['details'] else {}
            events.append(event('alert-'+str(r['id']),'alert','규칙 #'+str(r['rule_id'])+' 조건 충족',
                                r['timestamp'],r['created'],r['price'],details.get('snapshot',{}),rule_id=r['rule_id']))
        strategies=db.execute('SELECT s.* FROM paper_strategies s JOIN paper_positions p ON p.strategy_id=s.id WHERE p.symbol=? ORDER BY s.id DESC',(symbol,)).fetchall()
        for s in strategies:
            config=json.loads(s['config']);params=config['params'];key='strategy-'+str(s['id'])
            common=dict(group=key,strategy_id=s['id'],active=bool(s['enabled'] or s['active_slot']),created=s['created'])
            name=config.get('name') or '가상 규칙 #'+str(s['id'])
            if config['model'] in ('signals','trade_rule'):
                for side,c in params.items():
                    if not c['enabled']:continue
                    label=name+' · '+({'rise':'상승','fall':'하락','buy':'매수','sell':'매도'}[side])
                    if c['rsi']['enabled']:
                        lines.append(dict(common,id=key+'-'+side+'-rsi',metric='rsi',value=c['rsi']['value'],label=label+' 온도 기준'))
                    if c['volume']['enabled']:
                        lines.append(dict(common,id=key+'-'+side+'-volume',metric='volume',value=c['volume']['ratio'],label=label+' 거래 관심도'))
                    periods=([c['price_ma']['period']] if c['price_ma']['enabled'] else [])+([c['ma_cross']['fast'],c['ma_cross']['slow']] if c['ma_cross']['enabled'] else [])
                    for period in sorted(set(periods)):
                        lines.append(dict(common,id=key+'-'+side+'-ma-'+str(period),metric='price',period=period,label=label+' '+str(period)+'일 평균선'))
            elif config['model']=='rsi':
                for side in ('buy','sell'):
                    lines.append(dict(common,id=key+'-'+side,metric='rsi',value=params[side],label=name+' · '+('살' if side=='buy' else '팔')+' 온도 기준'))
            else:
                for key2 in (('fast','slow') if config['model']=='ma_cross' else ('period',)):
                    lines.append(dict(common,id=key+'-'+key2,metric='price',period=params[key2],label=name+' · '+str(params[key2])+'일 평균선'))
        trades=db.execute("SELECT e.*,s.config AS strategy_config FROM paper_events e JOIN paper_strategies s ON s.id=e.strategy_id WHERE e.symbol=? AND e.kind IN ('signal_buy','signal_sell','fill_buy','fill_sell') ORDER BY e.id DESC LIMIT 201",(symbol,)).fetchall()
        labels={'signal_buy':'매수 신호','signal_sell':'매도 신호','fill_buy':'가상 매수','fill_sell':'가상 매도'}
        for r in trades[:200]:
            d=json.loads(r['details']);config=json.loads(r['strategy_config'])
            label=('상승 신호' if r['kind']=='signal_buy' else '하락 신호') if config['model']=='signals' and not config.get('simulate') else labels[r['kind']]
            if config['model']=='trade_rule' and r['kind'] in ('signal_buy','signal_sell'):
                label='매수 조건 충족' if r['kind']=='signal_buy' else '매도 조건 충족'
            events.append(event('paper-'+str(r['id']),r['kind'],(config.get('name') or '규칙 #'+str(r['strategy_id']))+' · '+label,
                                r['observed'],r['created'],d.get('execution_price') or d.get('snapshot',{}).get('price'),
                                d.get('snapshot',{}),strategy_id=r['strategy_id']))
    return dict(lines=lines,events=sorted(events,key=lambda e:(e['observed'],e['id'])),
                events_truncated=len(alerts)>200 or len(trades)>200)
