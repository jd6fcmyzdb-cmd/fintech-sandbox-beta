from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App, SandboxServer
from paper import decision, validate, session_bounds
from chart_context import chart_context
import signals


def settings():
    return {side:dict(enabled=True,price_ma=dict(enabled=True,period=3),
                     rsi=dict(enabled=False,value=55 if side=='rise' else 45),
                     ma_cross=dict(enabled=False,fast=3,slow=6),volume=dict(enabled=False,ratio=1.5))
            for side in ('rise','fall')}


def bars(prices,day='2026-11-30'):
    days=[];current=date.fromisoformat(day)
    while len(days)<len(prices):
        if current.weekday()<5:days.append(current.isoformat())
        current-=timedelta(days=1)
    return [dict(day=d,price=str(p),volume='100') for d,p in zip(reversed(days),prices)]


class SignalTests(unittest.TestCase):
    def test_wilder_dmi_strength_direction_warmup_and_missing_ohlc(self):
        manual=[dict(high=h,low=l,price=c) for h,l,c in [(10,8,9),(12,9,11),(11,7,8),(13,8,12),(12,6,7),(14,9,13)]]
        checked=signals._dmi(manual,period=2)
        self.assertEqual([r['adx'] if r else None for r in checked],[None,None,None,25,25,31.25])
        self.assertAlmostEqual(checked[-1]['plus_di'],100*2.75/12.125)
        self.assertAlmostEqual(checked[-1]['minus_di'],100*1.25/12.125)
        def candles(prices):
            return [dict(r, high=str(float(r['price'])+1), low=str(float(r['price'])-1)) for r in bars(prices)]
        rising=candles(list(range(100,150)))
        values=signals._dmi(rising)
        self.assertIsNone(values[26]);self.assertAlmostEqual(values[27]['adx'],100)
        self.assertGreater(values[-1]['plus_di'],values[-1]['minus_di'])
        falling=candles(list(range(150,100,-1)))
        last=signals._dmi(falling)[-1]
        self.assertAlmostEqual(last['adx'],100);self.assertGreater(last['minus_di'],last['plus_di'])
        self.assertAlmostEqual(signals._dmi(candles([100]*50))[-1]['adx'],0)
        prefixed=[dict(day='2020-01-01',price='10')]+candles(list(range(100,150)))
        self.assertAlmostEqual(signals._dmi(prefixed)[-1]['adx'],100)
        rising[-1]['low']=None
        self.assertIsNone(signals._dmi(rising)[-1])
        rising[-1]['low']='10000'
        self.assertIsNone(signals._dmi(rising)[-1])

    def test_combined_adx_filter_crosses_only_when_strength_and_direction_agree(self):
        config=settings()
        for c in config.values():
            c['price_ma']['enabled']=False;c['adx']=dict(enabled=True,value=25)
        config=signals.validate(config)
        rows=[dict(r,high=str(float(r['price'])+1),low=str(float(r['price'])-1)) for r in bars([100]*50+list(range(101,130)))]
        hits=[]
        for n in range(29,len(rows)+1):
            current=rows[:n]
            result=signals.decision(config,dict(day=current[-1]['day']),current)
            if result[0]:hits.append(n)
            self.assertFalse(result[1])
        self.assertEqual(len(hits),1)
        cut=rows[:hits[0]];snap=dict(day=cut[-1]['day'])
        self.assertEqual(signals.decision(config,snap,rows),signals.decision(config,snap,cut))
        cut[-1]['low']=None
        self.assertIsNone(signals.decision(config,snap,cut)[0])
        legacy=signals.validate(settings())
        self.assertFalse(legacy['rise']['adx']['enabled'])
        config['rise']['adx']['value']=float('nan')
        with self.assertRaises(ValueError):signals.validate(config)

    def test_schema_rejects_unsafe_ranges_non_boolean_flags_and_directionless_volume(self):
        self.assertEqual(signals.validate(settings())['rise']['price_ma']['period'],3)
        mutations=[lambda x:x['rise']['price_ma'].update(period=0),lambda x:x['rise']['rsi'].update(value=float('nan')),
                   lambda x:x['rise']['ma_cross'].update(fast=6,slow=3),lambda x:x['rise'].update(enabled=1),
                   lambda x:x['rise']['volume'].update(ratio=99),lambda x:x['rise']['price_ma'].update(period=3.5),
                   lambda x:x['rise']['price_ma'].update(enabled=False),
                   lambda x:[x[s].update(enabled=False) for s in ('rise','fall')]]
        for mutation in mutations:
            config=settings();mutation(config)
            with self.subTest(config=config),self.assertRaises(ValueError):signals.validate(config)

    def test_combined_state_crossing_no_repeat_and_no_future_bar_leak(self):
        config=signals.validate(settings())
        first=bars([100]*25+[110]);snap=dict(day=first[-1]['day'])
        self.assertEqual(signals.decision(config,snap,first)[:2],(True,False))
        extra=first+[dict(day='2026-12-01',price='1',volume='999999')]
        self.assertEqual(signals.decision(config,snap,extra),signals.decision(config,snap,first))
        steady=bars([100]*25+[110,111],'2026-12-01')
        self.assertEqual(signals.decision(config,dict(day=steady[-1]['day']),steady)[:2],(False,False))
        fall=bars([100]*25+[110,111,90],'2026-12-02')
        self.assertEqual(signals.decision(config,dict(day=fall[-1]['day']),fall)[:2],(False,True))

    def test_volume_is_a_filter_and_missing_data_never_creates_a_hit(self):
        config=settings();config['rise']['volume']['enabled']=True
        rows=bars([100]*25+[110,111]);snap=dict(day=rows[-1]['day'])
        self.assertFalse(signals.decision(config,snap,rows)[0])
        rows[-1]['volume']='200'
        self.assertTrue(signals.decision(config,snap,rows)[0])
        rows[-1]['volume']=None
        self.assertIsNone(signals.decision(config,snap,rows)[0])

    def test_rsi_and_moving_average_combinations(self):
        config=settings();config['rise']['rsi']['enabled']=True
        rows=bars([100]*25+[110])
        self.assertTrue(signals.decision(config,dict(day=rows[-1]['day']),rows)[0])
        for c in config.values():c['ma_cross']['enabled']=True;c['price_ma']['enabled']=False
        self.assertTrue(signals.decision(config,dict(day=rows[-1]['day']),rows)[0])
        short=bars([100,110])
        self.assertIsNone(signals.decision(config,dict(day=short[-1]['day']),short)[0])

    def test_signal_only_and_simulated_execution_are_independent_and_restart_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'fixture.sqlite3')
            app.save_symbols([dict(symbol='005930')])
            first_close,_=session_bounds('005930','2026-11-30')
            request=dict(symbols=['005930'],model='signals',params=settings())
            with patch('paper.time.time',return_value=first_close-10000):
                alert_id=app.paper.start(request)['id']
                trade_id=app.paper.start(dict(request,simulate=True))['id']
            for day,prices in [('2026-11-30',[100]*25+[110]),('2026-12-01',[100]*25+[110,111]),('2026-12-02',[100]*25+[110,111,90])]:
                close,_=session_bounds('005930',day)
                snapshot=dict(day=day,price=str(prices[-1]),received_at=close+1800,source='yahoo')
                app.paper.daily('005930',snapshot,bars(prices,day),now=close+1800)
                app.paper.daily('005930',snapshot,bars(prices,day),now=close+1900)
                quote=dict(price=str(prices[-1]),timestamp=close+19*3600,received_at=close+19*3600,eligible=True,source='yahoo')
                app.paper.quote('005930',quote,now=quote['received_at'])
            state=app.paper.state(alert_id)
            self.assertEqual([e['kind'] for e in state['events']],['signal_sell','signal_buy'])
            self.assertEqual(state['positions'][0]['quantity'],'0')
            self.assertEqual(state['positions'][0]['initial'],'0')
            self.assertEqual(state['currencies']['KRW']['return_pct'],'0')
            trades=app.paper.state(trade_id)
            self.assertEqual([e['kind'] for e in trades['events']],['fill_sell','signal_sell','fill_buy','signal_buy'])
            restored=App(Path(directory)/'fixture.sqlite3').paper.state(alert_id)
            self.assertEqual(restored['event_total'],2)
            context=chart_context(app,'005930')
            self.assertTrue(any(line['period']==3 for line in context['lines']))
            self.assertTrue(any('상승 신호' in e['label'] for e in context['events']))
            event=state['events'][-1]
            event=dict(event,details=json.dumps(event['details']),strategy_config=json.dumps(state['strategy']['config']))
            push=Mock(enabled=True)
            server=SimpleNamespace(push=push,portfolio=lambda user_id:app)
            with patch.object(app.paper,'notifications',return_value=[event]):
                SandboxServer.queue_alerts(server,dict(id=1,username='fixture'))
            self.assertIn('상승 신호',push.queue.call_args.args[3])
            self.assertIn('기준 시각',push.queue.call_args.args[4])
            self.assertNotIn('가상 매매를 기록',push.queue.call_args.args[4])

    def test_partial_late_data_retries_do_not_duplicate_other_direction(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'fixture.sqlite3');app.save_symbols([dict(symbol='005930')])
            config=settings();config['rise']['volume']['enabled']=True
            close,_=session_bounds('005930','2026-11-30')
            with patch('paper.time.time',return_value=close-10000):app.paper.start(dict(symbols=['005930'],model='signals',params=config))
            rows=bars([100]*25+[90]);rows[-1]['volume']=None
            snapshot=dict(day='2026-11-30',price='90',received_at=close+1800)
            for _ in range(3):app.paper.daily('005930',snapshot,rows,now=close+1800)
            self.assertEqual(app.paper.state()['event_total'],1)
            rows[-1]['volume']='100'
            app.paper.daily('005930',snapshot,rows,now=close+1900)
            self.assertEqual(app.paper.state()['event_total'],1)

    def test_only_one_direction_is_allowed_for_alerts_but_not_virtual_trades(self):
        config=settings();config['fall']['enabled']=False
        data=dict(model='signals',params=config)
        self.assertFalse(validate(data)['simulate'])
        with self.assertRaises(ValueError):validate(dict(data,simulate=True))


if __name__=='__main__':unittest.main()
