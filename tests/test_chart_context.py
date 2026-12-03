from contextlib import closing
from pathlib import Path
import json
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from chart_context import chart_context


class ChartContextTests(unittest.TestCase):
    def test_own_rules_only_real_events_and_us_trading_day(self):
        with tempfile.TemporaryDirectory() as folder:
            alice=App(Path(folder)/'alice.sqlite3',kis=object());bob=App(Path(folder)/'bob.sqlite3',kis=object())
            alice.save_holdings([dict(symbol='AAPL')]);alice.save_rule(dict(symbol='AAPL',kind='above',value='200'))
            bob.save_holdings([dict(symbol='AAPL')]);bob.save_rule(dict(symbol='AAPL',kind='above',value='900'))
            self.assertEqual(chart_context(alice,'AAPL')['events'],[])
            # US Dec 2 16:00 is Dec 3 in Korea. Preserve the US chart date.
            stamp=1796245200
            with closing(alice.db()) as db,db:
                db.execute("INSERT INTO alerts(rule_id,symbol,kind,threshold,price,timestamp,created,mode,delivery,received_at,source) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (1,'AAPL','above','200','205',stamp,stamp+600,'market','app',stamp+600,'yahoo'))
            result=chart_context(alice,'AAPL')
            self.assertEqual(result['lines'][0]['value'],'200')
            self.assertEqual(result['events'][0]['day'],'2026-12-02')
            self.assertEqual(result['events'][0]['price'],'205')
            self.assertEqual(chart_context(bob,'AAPL')['events'],[])
            self.assertEqual(chart_context(alice,'005930')['lines'],[])
            self.assertTrue(alice.state()['rules'][0]['fulfilled'])

    def test_strategy_sma_lines_and_signal_fill_are_separate(self):
        from test_paper import request
        with tempfile.TemporaryDirectory() as folder:
            app=App(Path(folder)/'a.sqlite3');app.save_holdings([dict(symbol='005930')])
            sid=app.paper.start(request(model='ma_cross',params=dict(fast=5,slow=20)))['id']
            with closing(app.db()) as db,db:
                app.paper.event(db,sid,'005930','signal_buy',1796000000,dict(snapshot=dict(price='100',rsi=30)),1796000100)
                app.paper.event(db,sid,'005930','fill_buy',1796000200,dict(execution_price='101'),1796000300)
            result=chart_context(app,'005930')
            self.assertEqual([l['period'] for l in result['lines']],[5,20])
            self.assertEqual([e['kind'] for e in result['events']],['signal_buy','fill_buy'])
            self.assertEqual(result['events'][1]['price'],'101')


if __name__=='__main__':unittest.main()
