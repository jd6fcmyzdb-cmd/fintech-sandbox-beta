from contextlib import closing
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App, SandboxServer
from paper import validate, session_bounds
import signals
from test_signals import bars, settings


def trade_params():
    base=settings()
    result={}
    for action,direction,value in [('buy','fall',30),('sell','rise',70)]:
        c=deepcopy(base[direction]);c['direction']=direction
        c['price_ma']['enabled']=False;c['rsi']=dict(enabled=True,value=value)
        result[action]=c
    return result


class TradeRuleTests(unittest.TestCase):
    def test_multiple_stocks_share_one_identity_and_disable_reference_average_rules(self):
        from catalog import CATALOG
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'multi.sqlite3')
            app.save_symbols([dict(symbol=row['symbol']) for row in CATALOG])
            self.assertEqual(len(app.state()['holdings']),100)
            selected=['005930','000660','AAPL'];params=trade_params()
            rule=app.paper.start(dict(model='trade_rule',params=params,symbols=selected,reference_average='100'))['id']
            saved=app.paper.state(rule)
            self.assertEqual({p['symbol'] for p in saved['positions']},set(selected))
            self.assertIsNone(saved['strategy']['config']['reference_average'])
            self.assertEqual(saved['active_rule_count'],1)
            sim=app.paper.simulate_rule(dict(id=rule))['id']
            self.assertEqual({p['symbol'] for p in app.paper.state(sim)['positions']},set(selected))
            params['sell']['returns']=dict(enabled=True,take_profit=10,stop_loss=5,profit_enabled=True,loss_enabled=True)
            with self.assertRaisesRegex(ValueError,'종목을 하나만'):
                app.paper.start(dict(model='trade_rule',params=params,symbols=selected,reference_average='100'))
            self.assertEqual(app.paper.state(rule)['strategy'],saved['strategy'])

    def test_split_fills_survive_restart_and_match_replay_without_changing_original(self):
        from rule_replay import portfolio_path
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'split.sqlite3';app=App(path);app.save_symbols([dict(symbol='005930')])
            params=trade_params();params['buy']['parts']=3;params['sell']['parts']=3
            first_close,_=session_bounds('005930','2026-11-23')
            with patch('paper.time.time',return_value=first_close-10000):
                rule=app.paper.start(dict(name='분할',model='trade_rule',params=params,symbols=['005930']))['id']
                sim=app.paper.simulate_rule(dict(id=rule,krw_budget='900'))['id']
            original=deepcopy(app.paper.state(rule)['strategy'])
            dates=['2026-11-23','2026-11-24','2026-11-25','2026-11-26','2026-11-27','2026-11-30']
            for i,day in enumerate(dates):
                close,_=session_bounds('005930',day);price=100 if i<3 else 120
                with patch('paper.decision',return_value=(i<3,None if i==1 else i>=3,{'reason':'매도 지표 준비 중'})):
                    app.paper.daily('005930',dict(day=day,price=str(price),received_at=close+1800),[],now=close+1800)
                stamp=close+19*3600
                app.paper.quote('005930',dict(price=str(price),timestamp=stamp,received_at=stamp,eligible=True),now=stamp)
                app.paper.quote('005930',dict(price=str(price),timestamp=stamp,received_at=stamp,eligible=True),now=stamp)
                # Restart after every fill: allocation counters are persistent, not process globals.
                app=App(path)
                position=app.paper.state(sim)['positions'][0]
                self.assertEqual(Decimal(position['quantity']),Decimal([3,6,9,6,3,0][i]))
            state=app.paper.state(sim);fills=[e for e in reversed(state['events']) if e['kind'].startswith('fill_')]
            self.assertEqual([e['details']['part'] for e in fills],[1,2,3,1,2,3])
            self.assertEqual(Decimal(state['positions'][0]['cash']),1080)
            self.assertEqual(app.paper.state(rule)['strategy'],original)
            self.assertEqual(app.paper.state(rule)['event_total'],6)
            replayed=portfolio_path([dict(day=str(i),price=str(100 if i<3 else 120)) for i in range(6)],
                [dict(day=str(i),kind='signal_buy' if i<3 else 'signal_sell') for i in range(6)],'USD',params)
            self.assertEqual(Decimal(replayed['points'][-1]['account']['equity']),Decimal(1200))
            for bad in [0,6,True,1.5]:
                invalid=deepcopy(params);invalid['buy']['parts']=bad
                with self.assertRaises(ValueError):signals.validate_trade(invalid)

    def test_single_stock_templates_and_exact_percent_quote_alerts_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'single.sqlite3';app=App(path)
            app.save_symbols([dict(symbol=s) for s in ['005930','000660']])
            params=trade_params();sell=params['sell']
            sell['rsi']['enabled']=False
            sell['returns']=dict(enabled=True,take_profit=10,stop_loss=5,profit_enabled=True,loss_enabled=True)
            request=dict(name='수익 손실 점검',model='trade_rule',params=params,symbols=['005930'],reference_average='100')
            with self.assertRaises(ValueError):app.paper.start(dict(request,symbols=['005930','000660']))
            with self.assertRaises(ValueError):app.paper.start(dict(request,reference_average=None))
            template=app.paper.save_template(dict(name='나의 기준',params=params,reference_average='100',symbols=['005930']))
            self.assertNotIn('reference_average',template);self.assertNotIn('symbols',template)
            self.assertEqual(App(path).paper.templates()[0]['id'],template['id'])
            self.assertEqual(App(Path(directory)/'other.sqlite3').paper.templates(),[])
            with patch('paper.time.time',return_value=1000):rule=app.paper.start(request)['id']
            def quote(app,price,stamp,eligible=True):
                app.paper.quote('005930',dict(price=str(price),timestamp=stamp,received_at=stamp,eligible=eligible,source='yahoo'),now=stamp)
            quote(app,110,2000);quote(app,111,2001)
            app=App(path);quote(app,112,2002)
            self.assertEqual(app.paper.state(rule)['event_total'],1)
            quote(app,100,2003);quote(app,95,2004)
            self.assertEqual(app.paper.state(rule)['event_total'],2)
            quote(app,200,2005,False)
            self.assertEqual(app.paper.state(rule)['event_total'],2)
            event=app.paper.state(rule)['events'][-1]
            self.assertEqual(event['details']['readings']['take_profit_price'],'110.0')

    def test_simulator_return_threshold_uses_actual_virtual_entry_not_manual_average(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'fixture.sqlite3');app.save_symbols([dict(symbol='005930')])
            params=trade_params();params['sell']['rsi']['enabled']=False
            params['sell']['returns']=dict(enabled=True,take_profit=10,stop_loss=5,profit_enabled=True,loss_enabled=False)
            close,_=session_bounds('005930','2026-11-30')
            with patch('paper.time.time',return_value=close-10000):
                rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930'],reference_average='100'))['id']
                sim=app.paper.simulate_rule(dict(id=rule))['id']
            rows=bars([100]*25+[90]);app.paper.daily('005930',dict(day='2026-11-30',price='90',received_at=close+1800),rows,now=close+1800)
            for i,price in enumerate(['95','104.5','105']):
                stamp=close+19*3600+i*600
                app.paper.quote('005930',dict(price=price,timestamp=stamp,received_at=stamp,eligible=True),now=stamp)
            virtual=app.paper.state(sim)
            self.assertEqual([e['kind'] for e in virtual['events']],['fill_sell','signal_sell','fill_buy','signal_buy'])
            self.assertEqual(Decimal(virtual['events'][1]['details']['readings']['average']),Decimal('95'))
            self.assertAlmostEqual(float(virtual['currencies']['KRW']['return_pct']),(105/95-1)*100)
    def test_optional_sides_register_notify_and_save_but_cannot_simulate(self):
        for active in ('buy','sell'):
            with self.subTest(active=active), tempfile.TemporaryDirectory() as directory:
                app=App(Path(directory)/'fixture.sqlite3');app.save_symbols([dict(symbol='005930')])
                params=trade_params();other='sell' if active=='buy' else 'buy'
                params[other]['enabled']=False
                clean=signals.validate_trade(params)
                self.assertFalse(clean[other]['rsi']['enabled'])
                self.assertEqual(signals.describe_trade(clean,other),'사용하지 않음')
                for prices,expected in [([100]*25+[90],active=='buy'),([100]*25+[90,120],active=='sell')]:
                    rows=bars(prices)
                    hits=signals.trade_decision(clean,dict(day=rows[-1]['day']),rows)
                    self.assertEqual(hits[0 if active=='buy' else 1],expected)
                    self.assertFalse(hits[1 if active=='buy' else 0])
                close,_=session_bounds('005930','2026-11-30')
                with patch('paper.time.time',return_value=close-10000):
                    rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930']))['id']
                before=app.paper.state(rule)
                app.paper.save_template(dict(name='단일 조건',params=params))
                self.assertEqual(len(app.paper.templates()),1)
                with self.assertRaisesRegex(ValueError,'모두 설정'):
                    app.paper.simulate_rule(dict(id=rule))
                after=app.paper.state(rule)
                for key in ('strategy','positions','events','event_total'):self.assertEqual(after[key],before[key])
                day='2026-11-30';close,_=session_bounds('005930',day)
                rows=bars([100]*25+[90] if active=='buy' else [100]*25+[90,120],day)
                app.paper.daily('005930',dict(day=day,price=rows[-1]['price'],received_at=close+1800),rows,now=close+1800)
                events=app.paper.state(rule)['events']
                self.assertEqual([e['kind'] for e in events],['signal_'+active])
                monitor=app.paper.state(rule)['positions'][0]['monitor']['daily']
                self.assertEqual(monitor['checked_at'],close+1800)
                self.assertEqual(monitor['observed_at'],close)
                self.assertTrue(monitor[active]);self.assertFalse(monitor[other])
                restored=App(Path(directory)/'fixture.sqlite3')
                self.assertEqual(restored.paper.state(rule)['positions'][0]['monitor']['daily'],monitor)
        params=trade_params()
        params['buy']['enabled']=params['sell']['enabled']=False
        with self.assertRaisesRegex(ValueError,'하나 이상'):signals.validate_trade(params)

    def test_action_is_independent_of_rising_or_falling_direction(self):
        p=signals.validate_trade(trade_params())
        down=bars([100]*25+[90])
        self.assertEqual(signals.trade_decision(p,dict(day=down[-1]['day']),down)[:2],(True,False))
        up=bars([100]*25+[90,120],'2026-12-01')
        self.assertEqual(signals.trade_decision(p,dict(day=up[-1]['day']),up)[:2],(False,True))
        self.assertIn('30',signals.describe_trade(p,'buy'))
        p['sell']=deepcopy(p['buy'])
        with self.assertRaises(ValueError):signals.validate_trade(p)
        with self.assertRaises(ValueError):validate(dict(model='trade_rule',params={'buy':trade_params()['buy']}))

    def test_owned_rule_copy_identical_conditions_grouped_stocks_full_trade_and_push(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'rule.sqlite3')
            app.save_symbols([dict(symbol=s) for s in ['005930','000660']])
            first_close,_=session_bounds('005930','2026-11-30')
            with patch('paper.time.time',return_value=first_close-10000):
                rule=app.paper.start(dict(name='RSI 점검',model='trade_rule',params=trade_params(),symbols=['005930']))['id']
                simulation=app.paper.simulate_rule(dict(id=rule,krw_budget='1000000',params={'fake':'ignored'},symbols=['AAPL']))['id']
            state=app.paper.state(rule);sim=app.paper.state(simulation)
            self.assertEqual(len(state['positions']),1)
            self.assertEqual(sim['strategy']['config']['source_rule_id'],rule)
            self.assertEqual(state['strategy']['config']['params'],sim['strategy']['config']['params'])
            self.assertEqual([p['symbol'] for p in state['positions']],[p['symbol'] for p in sim['positions']])
            self.assertFalse(state['strategy']['config']['simulate']);self.assertTrue(sim['strategy']['config']['simulate'])
            for day,prices,fill in [('2026-11-30',[100]*25+[90],95),('2026-12-01',[100]*25+[90,120],125)]:
                close,_=session_bounds('005930',day)
                snapshot=dict(day=day,price=str(prices[-1]),received_at=close+1800,source='yahoo')
                for symbol in ['005930']:
                    app.paper.daily(symbol,snapshot,bars(prices,day),now=close+1800)
                    app.paper.daily(symbol,snapshot,bars(prices,day),now=close+1900)
                    app.paper.quote(symbol,dict(price=str(fill),timestamp=close+19*3600,received_at=close+19*3600,eligible=True),now=close+19*3600)
            state=app.paper.state(rule);sim=app.paper.state(simulation)
            self.assertEqual(state['event_total'],2)
            self.assertEqual(sim['event_total'],4)
            self.assertTrue(all(p['quantity']=='0' for p in state['positions']))
            self.assertAlmostEqual(float(sim['currencies']['KRW']['return_pct']),(125/95-1)*100)
            restored=App(Path(directory)/'rule.sqlite3')
            self.assertEqual(restored.paper.state(rule)['event_total'],2)
            events=[dict(e,details=json.dumps(e['details']),strategy_config=json.dumps(state['strategy']['config'])) for e in state['events']]
            events += [dict(e,details=json.dumps(e['details']),strategy_config=json.dumps(sim['strategy']['config'])) for e in sim['events']]
            push=Mock(enabled=True);server=SimpleNamespace(push=push,portfolio=lambda user_id:app)
            with patch.object(app.paper,'notifications',return_value=events):
                SandboxServer.queue_alerts(server,dict(id=1,username='fixture'))
            titles=[call.args[3] for call in push.queue.call_args_list]
            self.assertEqual(titles.count('매수 조건이 충족되었어요'),1)
            self.assertEqual(titles.count('매도 조건이 충족되었어요'),1)
            self.assertEqual(len(titles),2)
            other=App(Path(directory)/'other.sqlite3')
            with self.assertRaises(ValueError):other.paper.simulate_rule(dict(id=rule))
            def frozen(strategy_id):
                saved=app.paper.state(strategy_id)
                return {key:saved[key] for key in ('strategy','positions','events','currencies','event_total')}
            original={rule:frozen(rule),simulation:frozen(simulation)}
            added=app.paper.start(dict(name='추가 룰',model='trade_rule',params=trade_params(),symbols=['000660']))['id']
            added_sim=app.paper.simulate_rule(dict(id=added))['id']
            app.paper.stop(added);app.paper.stop(added_sim)
            self.assertEqual({rule:frozen(rule),simulation:frozen(simulation)},original)

    def test_batch_registration_has_one_identity_and_cancel_is_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            feed=type('Feed',(),{'source':'yahoo','indicator_snapshot':lambda self,symbol:None})()
            app=App(Path(directory)/'fixture.sqlite3',market=feed)
            app.save_symbols([dict(symbol=s) for s in ['005930','000660']])
            result=app.save_rule_batch(dict(symbols=['005930','000660'],kind='above',value='100'))
            rows=app.state()['rules'];self.assertEqual(len(rows),2)
            self.assertTrue(rows[0]['group_id']);self.assertEqual(rows[0]['group_id'],rows[1]['group_id'])
            ids=[r['id'] for r in result['created']]
            with self.assertRaises(ValueError):app.cancel_rule_batch(dict(ids=ids+[99999]))
            self.assertTrue(all(r['enabled'] for r in app.state()['rules']))
            app.cancel_rule_batch(dict(ids=ids))
            self.assertTrue(all(not r['enabled'] for r in app.state()['rules']))


if __name__=='__main__':unittest.main()
