from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json,sys,tempfile,time,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from test_trade_rules import trade_params
from test_signals import bars
from rule_replay import preview,replay

class RuleLibraryTests(unittest.TestCase):
    def test_soft_delete_preserves_config_trades_and_independent_simulation(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
            sim=app.paper.simulate_rule(dict(id=rule))['id'];now=time.time()
            with closing(app.db()) as db,db:
                app.paper.event(db,rule,'005930','signal_buy',now,dict(summary='original'),now)
                app.paper.event(db,sim,'005930','fill_buy',now,dict(execution_price='100'),now)
                original=[dict(r) for r in db.execute('SELECT * FROM paper_events ORDER BY id')]
                config=db.execute('SELECT config FROM paper_strategies WHERE id=?',(rule,)).fetchone()[0]
            sim_before=app.paper.state(sim)
            ids=app.paper.delete(rule);self.assertEqual(len(ids),1)
            self.assertEqual(app.paper.state()['active_rule_count'],0)
            self.assertEqual(app.paper.state()['active_simulation_count'],1)
            self.assertEqual(app.paper.state()['trash'][0]['id'],rule)
            self.assertEqual(app.paper.notifications(now+1)[0]['strategy_id'],sim)
            with self.assertRaises(ValueError):app.paper.state(rule)
            with self.assertRaises(ValueError):app.paper.simulate_rule(dict(id=rule))
            app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120],'2026-12-04'))
            with self.assertRaises(ValueError):replay(app,rule)
            with closing(app.db()) as db:
                self.assertEqual([dict(r) for r in db.execute('SELECT * FROM paper_events ORDER BY id')],original)
                self.assertEqual(db.execute('SELECT config FROM paper_strategies WHERE id=?',(rule,)).fetchone()[0],config)
            after=app.paper.state(sim)
            for key in ('strategy','positions','events','currencies'):self.assertEqual(after[key],sim_before[key])
            app.paper.restore(rule);restored=app.paper.state(rule)
            self.assertFalse(restored['strategy']['active_slot']);self.assertEqual(restored['event_total'],1)
            self.assertEqual(restored['strategy']['config']['params'],sim_before['strategy']['config']['params'])
            app.paper.delete(sim);app.paper.delete(rule)
            empty=app.paper.state();self.assertIsNone(empty['strategy']);self.assertEqual(len(empty['trash']),2)
            reopened=App(Path(directory)/'a.sqlite3');self.assertEqual(len(reopened.paper.state()['trash']),2)
            other=App(Path(directory)/'other.sqlite3')
            with self.assertRaises(ValueError):other.paper.delete(rule)
            with self.assertRaises(ValueError):other.paper.restore(rule)
            with self.assertRaises(ValueError):app.paper.delete(True)

    def test_template_removal_and_restore_do_not_touch_saved_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
            before=app.paper.state(rule)['strategy']
            template=app.paper.save_template(dict(name='내 기준',params=trade_params()))
            app.paper.delete_template('trend');app.paper.delete_template(template['id'])
            self.assertEqual(app.paper.templates(),[]);self.assertEqual(len(app.paper.template_trash()),2)
            app.paper.save_template(dict(name='추가 기준',params=trade_params()))
            app.paper.restore_template(template['id']);app.paper.restore_template('trend')
            self.assertEqual(len(app.paper.templates()),2)
            self.assertEqual(app.paper.templates()[0]['params'],template['params'])
            self.assertEqual(app.paper.state(rule)['strategy'],before)
            other=App(Path(directory)/'other.sqlite3')
            self.assertEqual(other.paper.template_trash(),[])
            with self.assertRaises(ValueError):other.paper.delete_template(template['id'])
            with self.assertRaises(ValueError):other.paper.restore_template(template['id'])
            with self.assertRaises(ValueError):app.paper.delete_template('arbitrary')

    def test_draft_preview_uses_cache_and_does_not_register_or_change_portfolio(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120,90,125],'2026-12-04'))
            draft=dict(name='임시 기준',model='trade_rule',params=trade_params(),symbols=['005930'])
            before=app.paper.state();result=preview(app,draft)
            self.assertTrue(result['draft']);self.assertIsNone(result['strategy_id']);self.assertTrue(result['events'])
            self.assertEqual(app.paper.state(),before)
            with self.assertRaises(ValueError):preview(app,dict(draft,symbols=['AAPL']))
            with self.assertRaises(ValueError):preview(app,draft,'AAPL')
            draft['params']['sell']['enabled']=False
            single=preview(app,draft);self.assertNotIn('simulation',single)

if __name__=='__main__':unittest.main()
