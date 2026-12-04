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
                rule=app.paper.start(dict(name='RSI 점검',model='trade_rule',params=trade_params(),symbols=['005930','000660']))['id']
                simulation=app.paper.simulate_rule(dict(id=rule,krw_budget='1000000',params={'fake':'ignored'},symbols=['AAPL']))['id']
            state=app.paper.state(rule);sim=app.paper.state(simulation)
            self.assertEqual(len(state['positions']),2)
            self.assertEqual(sim['strategy']['config']['source_rule_id'],rule)
            self.assertEqual(state['strategy']['config']['params'],sim['strategy']['config']['params'])
            self.assertEqual([p['symbol'] for p in state['positions']],[p['symbol'] for p in sim['positions']])
            self.assertFalse(state['strategy']['config']['simulate']);self.assertTrue(sim['strategy']['config']['simulate'])
            for day,prices,fill in [('2026-11-30',[100]*25+[90],95),('2026-12-01',[100]*25+[90,120],125)]:
                close,_=session_bounds('005930',day)
                snapshot=dict(day=day,price=str(prices[-1]),received_at=close+1800,source='yahoo')
                for symbol in ['005930','000660']:
                    app.paper.daily(symbol,snapshot,bars(prices,day),now=close+1800)
                    app.paper.daily(symbol,snapshot,bars(prices,day),now=close+1900)
                    app.paper.quote(symbol,dict(price=str(fill),timestamp=close+19*3600,received_at=close+19*3600,eligible=True),now=close+19*3600)
            state=app.paper.state(rule);sim=app.paper.state(simulation)
            self.assertEqual(state['event_total'],4)
            self.assertEqual(sim['event_total'],8)
            self.assertTrue(all(p['quantity']=='0' for p in state['positions']))
            self.assertAlmostEqual(float(sim['currencies']['KRW']['return_pct']),(125/95-1)*100)
            restored=App(Path(directory)/'rule.sqlite3')
            self.assertEqual(restored.paper.state(rule)['event_total'],4)
            events=[dict(e,details=json.dumps(e['details']),strategy_config=json.dumps(state['strategy']['config'])) for e in state['events']]
            events += [dict(e,details=json.dumps(e['details']),strategy_config=json.dumps(sim['strategy']['config'])) for e in sim['events']]
            push=Mock(enabled=True);server=SimpleNamespace(push=push,portfolio=lambda user_id:app)
            with patch.object(app.paper,'notifications',return_value=events):
                SandboxServer.queue_alerts(server,dict(id=1,username='fixture'))
            titles=[call.args[3] for call in push.queue.call_args_list]
            self.assertEqual(titles.count('매수 조건이 충족되었어요'),2)
            self.assertEqual(titles.count('매도 조건이 충족되었어요'),2)
            self.assertEqual(len(titles),4)
            other=App(Path(directory)/'other.sqlite3')
            with self.assertRaises(ValueError):other.paper.simulate_rule(dict(id=rule))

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
