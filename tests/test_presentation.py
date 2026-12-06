from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from accounts import Accounts
from test_trade_rules import trade_params
from test_signals import bars
import presentation

class PresentationTests(unittest.TestCase):
    def test_owned_saved_rule_uses_real_cached_history_without_mutations(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'p.sqlite3');app.save_symbols([dict(symbol='005930')])
            rule=app.paper.start(dict(name='RSI 시연',model='trade_rule',params=trade_params(),symbols=['005930']))['id']
            app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120,90,125],'2026-12-04'))
            before=app.paper.state(rule)
            result=presentation.prepare(app,rule,'005930',20)
            self.assertTrue(result['events']);self.assertEqual(result['presentation']['total'],len(result['events']))
            self.assertEqual(app.paper.state(rule),before)
            accounts=Accounts(Path(directory)/'accounts')
            accounts.save_setting('presentation-1',result)
            user=dict(id=1,username='fixture');push=Mock();push.queue.return_value=2
            ids=result['presentation']['selected_event_ids'];run=result['presentation']['id']
            self.assertEqual(presentation.send(accounts,push,user,run,ids)['queued'],2*len(ids))
            titles=[c.args[3] for c in push.queue.call_args_list]
            self.assertTrue(any('매수' in t for t in titles));self.assertTrue(any('매도' in t for t in titles))
            for call in push.queue.call_args_list:
                self.assertEqual(call.kwargs['kind'],'presentation')
                self.assertIn('과거 기준 2026-',call.args[4]);self.assertIn('현재 매매 신호가 아닙니다',call.args[4])
            original=[c.args[1] for c in push.queue.call_args_list]
            presentation.send(accounts,push,user,run,ids)
            self.assertEqual([c.args[1] for c in push.queue.call_args_list[len(ids):]],original)
            push.alert_states.return_value={str(original[0]):dict(accepted=2)}
            report=presentation.report(accounts,push,1,run)
            self.assertEqual(report['delivery']['accepted'],2);self.assertEqual(report['total'],len(result['events']))
            self.assertIn('max_drawdown_pct',report['account'])
            with self.assertRaises(ValueError):presentation.owned(accounts,2,run)
            with self.assertRaises(ValueError):presentation.send(accounts,push,user,run,['forged-event'])
            with self.assertRaises(ValueError):presentation.send(accounts,push,user,'forged-run',ids)
            with patch('presentation.time.time',return_value=result['presentation']['created']+901):
                with self.assertRaises(ValueError):presentation.owned(accounts,1,run)
            self.assertEqual(app.paper.state(rule),before)
            other=App(Path(directory)/'other.sqlite3');other.market=app.market
            with self.assertRaises(ValueError):presentation.prepare(other,rule,'005930')
            with self.assertRaises(ValueError):presentation.prepare(app,rule,'AAPL')

    def test_push_selection_bounded_covers_sides_and_does_not_fabricate_events(self):
        events=[dict(id=str(i),day=f'2026-{i//28+1:02}-{i%28+1:02}',kind='signal_sell' if i%3 else 'signal_buy') for i in range(200)]
        for limit in (4,8,20):
            chosen=presentation.choose_events(events,limit)
            self.assertLessEqual(len(chosen),limit)
            self.assertEqual({e['kind'] for e in chosen},{'signal_buy','signal_sell'})
            self.assertTrue(all(e in events for e in chosen))
            self.assertEqual(len({e['id'] for e in chosen}),len(chosen))
        self.assertEqual(presentation.choose_events([],20),[])

    def test_zero_signals_and_one_side_report_no_fake_profit(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'p.sqlite3');app.save_symbols([dict(symbol='005930')])
            params=trade_params();params['sell']['enabled']=False
            rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930']))['id']
            app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*50,'2026-12-04'))
            result=presentation.prepare(app,rule,'005930')
            self.assertEqual(result['presentation']['total'],0);self.assertNotIn('simulation',result)
            app.market.daily_history=lambda symbol:[]
            with self.assertRaises(ValueError):presentation.prepare(app,rule,'005930')

if __name__=='__main__':unittest.main()
