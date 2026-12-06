"""Synthetic rule-flow diagnostics in a disposable local database, never market cache."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
import time
from database import Database
from market_schedule import calendar
from paper import session_bounds


def verify_rule_flow(app_factory):
    today=datetime.now(ZoneInfo('Asia/Seoul')).date()
    cal=calendar('KR',today.year)
    last=cal.next_session(cal.date_to_session(today.isoformat(),direction='next'))
    days=list(cal.sessions_window(last,-30))
    day=last.date().isoformat();close,_=session_bounds('005930',day)
    configs={side:dict(enabled=False,direction='fall' if side=='buy' else 'rise',
        price_ma=dict(enabled=False,period=20),rsi=dict(enabled=True,value=30 if side=='buy' else 70),
        ma_cross=dict(enabled=False,fast=20,slow=60),volume=dict(enabled=False,ratio=1.5),adx=dict(enabled=False,value=25)) for side in ('buy','sell')}
    results=[]
    with TemporaryDirectory(prefix='fintech-rule-diagnostic-') as directory:
        path=Path(directory)/'test.sqlite3'
        # Explicit empty URL ensures a hosted DATABASE_URL is never used here.
        app=app_factory(path,kis=object(),database=Database(path,'fintech_user_1',url=''))
        app.save_symbols([dict(symbol='005930')])
        for active,price in [('buy',90),('sell',110)]:
            params=deepcopy(configs);params[active]['enabled']=True
            rule=app.paper.start(dict(name='TEST-KR '+active,model='trade_rule',params=params,symbols=['005930']))['id']
            rows=[dict(day=d.date().isoformat(),price=str(price if i==len(days)-1 else 100),volume='1000') for i,d in enumerate(days)]
            snapshot=dict(day=day,price=str(price),received_at=close+1800,source='synthetic_test')
            app.paper.daily('005930',snapshot,rows,now=close+1800)
            app.paper.daily('005930',snapshot,rows,now=close+1801)
            events=app.paper.state(rule)['events']
            expected='signal_'+active
            if [e['kind'] for e in events]!=[expected]:raise ValueError('테스트 종목의 단방향 조건 판단을 확인하지 못했어요.')
            # Reopen the database, then evaluate the identical bar: no duplicate.
            restored=app_factory(path,kis=object(),database=Database(path,'fintech_user_1',url=''))
            restored.paper.daily('005930',snapshot,rows,now=close+1802)
            if restored.paper.state(rule)['event_total']!=1:raise ValueError('테스트 중 중복 신호가 확인됐어요.')
            results.append(dict(side=active,kind=expected,price=price,rsi=events[0]['details']['readings']['주가 온도'],records=1,restart_deduplicated=True))
    return dict(symbol='TEST-KR',synthetic=True,events=len(results),checks=results,verified_at=time.time())

