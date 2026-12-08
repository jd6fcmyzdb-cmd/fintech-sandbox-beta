from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from test_trade_rules import trade_params
from paper import session_bounds


class RuleUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'portfolio.sqlite3';self.app=App(self.path)
        self.app.save_symbols([dict(symbol='005930')])
        self.rule=self.app.paper.start(dict(name='original',model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        self.sim=self.app.paper.simulate_rule(dict(id=self.rule,krw_budget='1000'))['id']

    def request(self,sync=False):
        detail=self.app.paper.state(self.rule)
        params=deepcopy(detail['strategy']['config']['params']);params['buy']['rsi']['value']=35
        return dict(id=self.rule,revision=detail['strategy']['config'].get('revision',0),settings=dict(name='updated',params=params,reference_average=None),sync_simulations=sync,
            linked_versions=[dict(id=r['id'],revision=r['revision']) for r in detail['linked_simulations']])

    def test_rule_only_then_sync_preserves_ledger_and_audits_runtime(self):
        with closing(self.app.db()) as db,db:
            db.execute("UPDATE paper_positions SET cash='400',quantity='6',cost='600',last_price='110',last_day='2026-11-23',pending=? WHERE strategy_id=?",(json.dumps(dict(side='sell',signal_id=1,observed=1,expires=9999999999)),self.sim))
            self.app.paper.event(db,self.sim,'005930','fill_buy',10,dict(quantity='6',execution_price='100'),11)
            db.execute('INSERT INTO app_settings VALUES(?,?)',('split-plan:'+str(self.sim)+':005930','{"buy_done":2}'))
        before=self.app.paper.state(self.sim);old_event=deepcopy(before['events'][0])
        self.app.paper.update(self.request(False))
        self.assertEqual(self.app.paper.state(self.sim)['strategy'],before['strategy'])
        with patch('paper.time.time',return_value=1234567890):result=self.app.paper.update(self.request(True))
        self.assertEqual(result['synced_ids'],[self.sim]);after=App(self.path).paper.state(self.sim)
        for field in ('initial','cash','quantity','cost','last_price','last_quote','last_day'):
            self.assertEqual(after['positions'][0][field],before['positions'][0][field])
        self.assertEqual(next(e for e in after['events'] if e['id']==old_event['id']),old_event)
        self.assertIsNone(after['positions'][0]['pending'])
        self.assertEqual(after['strategy']['created'],before['strategy']['created'])
        self.assertEqual(after['strategy']['config']['params']['buy']['rsi']['value'],35)
        self.assertEqual(after['strategy']['config']['krw_budget'],'1000')
        self.assertEqual(after['strategy']['config']['source_rule_id'],self.rule)
        with closing(self.app.db()) as db:
            audit=json.loads(db.execute('SELECT value FROM app_settings WHERE name=?',('paper-revision:'+str(self.sim)+':1',)).fetchone()[0])
        self.assertTrue(audit['positions'][0]['pending']);self.assertIn('split-plan:'+str(self.sim)+':005930',audit['runtime'])

    def test_atomic_validation_conflicts_and_account_isolation(self):
        before=self.app.paper.state(self.rule)['strategy'];request=self.request(True)
        request['settings']['params']['sell']['enabled']=False
        for key in ('price_ma','rsi','ma_cross','volume','adx','returns'):request['settings']['params']['sell'][key]['enabled']=False
        with self.assertRaises(ValueError):self.app.paper.update(request)
        self.assertEqual(self.app.paper.state(self.rule)['strategy'],before)
        request=self.request(True);request['linked_versions'][0]['revision']=999
        with self.assertRaises(ValueError):self.app.paper.update(request)
        with self.assertRaises(ValueError):self.app.paper.update(dict(self.request(),revision=999))
        other=App(Path(self.tmp.name)/'other.sqlite3')
        with self.assertRaises(ValueError):other.paper.update(self.request())
        self.app.paper.stop(self.rule)
        with self.assertRaises(ValueError):self.app.paper.update(self.request())

    def test_changed_conditions_do_not_apply_to_an_old_daily_snapshot(self):
        close,_=session_bounds('005930','2026-11-23')
        with patch('paper.time.time',return_value=close+60):self.app.paper.update(self.request(True))
        with patch('paper.decision',return_value=(True,False,{})) as decision:
            self.app.paper.daily('005930',dict(day='2026-11-23',price='100',received_at=close+1900),[],now=close+1900)
        decision.assert_not_called()

    def test_all_linked_simulations_update_together_without_new_strategies(self):
        another=self.app.paper.simulate_rule(dict(id=self.rule,krw_budget='2000'))['id']
        result=self.app.paper.update(self.request(True))
        self.assertEqual(set(result['synced_ids']),{self.sim,another})
        for strategy in (self.rule,self.sim,another):
            self.assertEqual(self.app.paper.state(strategy)['strategy']['config']['params']['buy']['rsi']['value'],35)
        self.assertEqual(self.app.paper.state()['active_count'],3)

    def test_standalone_simulation_edit_does_not_change_source_rule(self):
        original=deepcopy(self.app.paper.state(self.rule)['strategy'])
        data=self.request();data.update(id=self.sim,linked_versions=[])
        self.app.paper.update(data)
        self.assertEqual(self.app.paper.state(self.rule)['strategy'],original)
        self.assertEqual(self.app.paper.state(self.sim)['strategy']['config']['params']['buy']['rsi']['value'],35)

    def test_legacy_simulators_keep_identity_budgets_and_records(self):
        for model,params,changed in [('rsi',dict(buy=30,sell=70),dict(buy=35,sell=75)),('ma_cross',dict(fast=3,slow=5),dict(fast=5,slow=10)),('price_ma',dict(period=5),dict(period=10))]:
            with self.subTest(model=model):
                strategy=self.app.paper.start(dict(model=model,params=params,symbols=['005930'],krw_budget='4321'))['id']
                before=self.app.paper.state(strategy)
                self.app.paper.update(dict(id=strategy,revision=0,settings=dict(name='legacy edit',params=changed),sync_simulations=False))
                after=self.app.paper.state(strategy)
                self.assertEqual(after['strategy']['id'],strategy);self.assertEqual(after['strategy']['created'],before['strategy']['created'])
                self.assertEqual(after['strategy']['config']['model'],model);self.assertEqual(after['strategy']['config']['params'],changed)
                self.assertEqual(after['positions'][0]['initial'],'4321');self.assertEqual(after['positions'][0]['cash'],'4321')


if __name__=='__main__':unittest.main()
